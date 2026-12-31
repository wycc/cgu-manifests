"""
Kubernetes 客戶端
"""

from kubernetes import client, config
from kubernetes.client.rest import ApiException
from typing import List, Optional, Dict
import json
import logging
import math
import threading
import time
from urllib.parse import urlencode
from urllib.request import urlopen

from urllib3.exceptions import ReadTimeoutError
from urllib3.util.retry import Retry

from .config import settings

logger = logging.getLogger(__name__)


class _RetryExceptReadTimeout(Retry):
    """連線中斷可以重試，讀取逾時不重試：urllib3 預設重試 3 次，等待時間會變成 4 倍"""
    
    def increment(self, method=None, url=None, response=None, error=None, *args, **kwargs):
        if isinstance(error, ReadTimeoutError):
            raise error
        return super().increment(method, url, response, error, *args, **kwargs)


class KubernetesClient:
    """
    Kubernetes API 客戶端（單例模式）
    
    功能：
    - 自動檢測叢集內/外配置
    - 提供 CoreV1Api 實例
    - 錯誤處理和重試
    """
    
    _instance: Optional['KubernetesClient'] = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        if not hasattr(self, '_initialized'):
            self._gpu_metrics_cache: List[Dict] = []
            self._gpu_metrics_cache_time = 0.0
            self._gpu_metrics_lock = threading.Lock()
            self._initialize()
            self._initialized = True
    
    def _initialize(self):
        """初始化 Kubernetes 客戶端"""
        try:
            if settings.USE_INCLUSTER_CONFIG:
                # 嘗試叢集內配置
                logger.info("Loading in-cluster Kubernetes configuration")
                config.load_incluster_config()
            else:
                # 使用本地 kubeconfig
                logger.info(f"Loading Kubernetes configuration from {settings.KUBECONFIG_PATH}")
                config.load_kube_config(config_file=settings.KUBECONFIG_PATH)
            
            self.core_v1 = self._create_core_v1()
            logger.info("Kubernetes client initialized successfully")
            
        except Exception as e:
            logger.error(f"Failed to initialize Kubernetes client: {e}")
            # 嘗試備用配置
            try:
                logger.info("Trying alternative configuration...")
                config.load_kube_config()
                self.core_v1 = self._create_core_v1()
                logger.info("Kubernetes client initialized with kubeconfig")
            except Exception as fallback_error:
                logger.error(f"All Kubernetes configuration attempts failed: {fallback_error}")
                raise
    
    @staticmethod
    def _create_core_v1() -> client.CoreV1Api:
        """建立 API 客戶端，最多重試一次"""
        configuration = client.Configuration.get_default_copy()
        configuration.retries = _RetryExceptReadTimeout(total=1)
        return client.CoreV1Api(client.ApiClient(configuration))
    
    @staticmethod
    def _timeout() -> tuple:
        return (settings.K8S_CONNECT_TIMEOUT, settings.K8S_READ_TIMEOUT)
    
    def get_gpu_nodes(self) -> List[client.V1Node]:
        """
        獲取所有具有 GPU 的節點
        
        Returns:
            List[V1Node]: GPU 節點列表
        """
        try:
            # 列出所有節點
            nodes = self.core_v1.list_node(_request_timeout=self._timeout())
            gpu_nodes = []
            
            for node in nodes.items:
                # 檢查節點是否有 GPU 資源
                if node.status and node.status.capacity:
                    gpu_capacity = node.status.capacity.get(settings.GPU_RESOURCE_NAME)
                    if gpu_capacity and int(gpu_capacity) > 0:
                        # 檢查節點狀態是否 Ready
                        is_ready = False
                        if node.status.conditions:
                            for condition in node.status.conditions:
                                if condition.type == "Ready" and condition.status == "True":
                                    is_ready = True
                                    break
                        
                        if is_ready:
                            gpu_nodes.append(node)
                            logger.debug(f"Found GPU node: {node.metadata.name} with {gpu_capacity} GPUs")
            
            logger.info(f"Found {len(gpu_nodes)} GPU nodes")
            return gpu_nodes
            
        except ApiException as e:
            logger.error(f"Kubernetes API error when listing nodes: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error when listing GPU nodes: {e}")
            raise
    
    def get_pods_using_gpus(self) -> List[client.V1Pod]:
        """
        獲取所有使用 GPU 的 Pods
        
        Returns:
            List[V1Pod]: 使用 GPU 的 Pod 列表
        """
        try:
            # 列出所有命名空間的 pods
            # 排除 pullimage（預拉映像的 pod 不使用 GPU，曾堆積數萬個拖垮查詢），
            # resource_version="0" 由 API server 快取回應
            pods = self.core_v1.list_pod_for_all_namespaces(
                field_selector="status.phase!=Succeeded,status.phase!=Failed,metadata.namespace!=pullimage",
                resource_version="0",
                _request_timeout=self._timeout(),
            )
            gpu_pods = []
            
            for pod in pods.items:
                # 檢查 pod 是否請求 GPU
                if self._pod_requests_gpu(pod):
                    # 只包含 Running 或 Pending 狀態的 pods
                    if pod.status.phase in ["Running", "Pending"]:
                        gpu_pods.append(pod)
                        logger.debug(f"Found GPU pod: {pod.metadata.namespace}/{pod.metadata.name}")
            
            logger.info(f"Found {len(gpu_pods)} pods using GPUs")
            return gpu_pods
            
        except ApiException as e:
            logger.error(f"Kubernetes API error when listing pods: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error when listing GPU pods: {e}")
            raise
    
    def get_pods_by_namespace(self, namespace: str) -> List[client.V1Pod]:
        """
        獲取特定 namespace 的 Pods
        
        Args:
            namespace: Namespace 名稱
            
        Returns:
            List[V1Pod]: Pod 列表
        """
        try:
            pods = self.core_v1.list_namespaced_pod(
                namespace=namespace,
                _request_timeout=self._timeout(),
            )
            logger.info(f"Found {len(pods.items)} pods in namespace {namespace}")
            return pods.items
            
        except ApiException as e:
            if e.status == 404:
                logger.warning(f"Namespace {namespace} not found")
                return []
            logger.error(f"Kubernetes API error when listing pods in namespace {namespace}: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error when listing pods in namespace {namespace}: {e}")
            raise
    
    def _pod_requests_gpu(self, pod: client.V1Pod) -> bool:
        """
        檢查 pod 是否請求 GPU 資源
        
        Args:
            pod: Kubernetes Pod 對象
            
        Returns:
            bool: 是否請求 GPU
        """
        if not pod.spec or not pod.spec.containers:
            return False
        
        for container in pod.spec.containers:
            if container.resources and container.resources.requests:
                gpu_request = container.resources.requests.get(settings.GPU_RESOURCE_NAME)
                if gpu_request and int(gpu_request) > 0:
                    return True
        
        return False
    
    def get_pod_gpu_requests(self, pod: client.V1Pod) -> int:
        """
        獲取 pod 請求的 GPU 總數
        
        Args:
            pod: Kubernetes Pod 對象
            
        Returns:
            int: GPU 請求總數
        """
        total_requests = 0
        
        if not pod.spec or not pod.spec.containers:
            return 0
        
        for container in pod.spec.containers:
            if container.resources and container.resources.requests:
                gpu_request = container.resources.requests.get(settings.GPU_RESOURCE_NAME, 0)
                total_requests += int(gpu_request)
        
        return total_requests
    
    def get_pod_gpu_limits(self, pod: client.V1Pod) -> int:
        """
        獲取 pod 的 GPU 限制總數
        
        Args:
            pod: Kubernetes Pod 對象
            
        Returns:
            int: GPU 限制總數
        """
        total_limits = 0
        
        if not pod.spec or not pod.spec.containers:
            return 0
        
        for container in pod.spec.containers:
            if container.resources and container.resources.limits:
                gpu_limit = container.resources.limits.get(settings.GPU_RESOURCE_NAME, 0)
                total_limits += int(gpu_limit)
        
        return total_limits
    
    def get_gpu_metrics_from_pod(
        self,
        namespace: str,
        pod_name: str,
        container_name: Optional[str] = None
    ) -> Optional[List[Dict]]:
        """從 Prometheus 的 DCGM 指標取得指定 Pod 使用的 GPU 資料。"""
        del container_name

        metrics = [
            metric.copy()
            for metric in self._get_all_gpu_metrics()
            if metric['namespace'] == namespace and metric['pod_name'] == pod_name
        ]
        metrics.sort(key=lambda metric: metric['index'])
        return metrics or None
    
    def _get_all_gpu_metrics(self) -> List[Dict]:
        """
        取得全部 GPU 指標，5 秒內重複使用上一次的結果。
        
        查詢失敗時同樣記住 5 秒（視為沒有資料），否則 Prometheus 逾時時每個 pod 都要各等一次。
        """
        with self._gpu_metrics_lock:
            if time.monotonic() - self._gpu_metrics_cache_time > 5:
                try:
                    self._gpu_metrics_cache = self._query_gpu_metrics()
                except Exception as e:
                    logger.error(f"Failed to get DCGM metrics from Prometheus: {e}")
                    self._gpu_metrics_cache = []
                self._gpu_metrics_cache_time = time.monotonic()
            return self._gpu_metrics_cache
    
    def _query_gpu_metrics(self) -> List[Dict]:
        """向 Prometheus 查詢 DCGM 指標，失敗時拋出例外"""
        query = (
            '{__name__=~"DCGM_FI_DEV_(GPU_UTIL|MEM_COPY_UTIL|FB_USED|'
            'FB_FREE|GPU_TEMP|POWER_USAGE)"}'
        )
        url = f"{settings.PROMETHEUS_URL.rstrip('/')}/api/v1/query?{urlencode({'query': query})}"
        with urlopen(url, timeout=10) as response:
            payload = json.load(response)

        if payload.get('status') != 'success':
            raise RuntimeError(f"Prometheus query failed: {payload}")

        metrics_by_gpu: Dict[tuple, Dict] = {}
        field_by_metric = {
            'DCGM_FI_DEV_GPU_UTIL': 'utilization_gpu',
            'DCGM_FI_DEV_MEM_COPY_UTIL': 'utilization_memory',
            'DCGM_FI_DEV_FB_USED': 'memory_used',
            'DCGM_FI_DEV_FB_FREE': 'memory_free',
            'DCGM_FI_DEV_GPU_TEMP': 'temperature',
            'DCGM_FI_DEV_POWER_USAGE': 'power_draw',
        }

        for result in payload.get('data', {}).get('result', []):
            labels = result.get('metric', {})
            metric_name = labels.get('__name__')
            field_name = field_by_metric.get(metric_name)
            exported_namespace = labels.get('exported_namespace')
            exported_pod = labels.get('exported_pod')
            gpu_index = labels.get('gpu')
            if not field_name or not exported_namespace or not exported_pod or gpu_index is None:
                continue

            try:
                value = float(result['value'][1])
                index = int(gpu_index)
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            if field_name != 'power_draw':
                value = round(value)

            key = (exported_namespace, exported_pod, index)
            metric = metrics_by_gpu.setdefault(key, {
                'namespace': exported_namespace,
                'pod_name': exported_pod,
                'index': index,
                'name': labels.get('modelName'),
                'power_limit': None,
            })
            metric[field_name] = value

        for metric in metrics_by_gpu.values():
            memory_used = metric.get('memory_used')
            memory_free = metric.pop('memory_free', None)
            if memory_used is not None and memory_free is not None:
                metric['memory_total'] = memory_used + memory_free

        return list(metrics_by_gpu.values())
    
    def check_connection(self) -> bool:
        """
        檢查 Kubernetes API 連接狀態
        
        Returns:
            bool: 連接是否正常
        """
        try:
            self.core_v1.get_api_resources(_request_timeout=self._timeout())
            return True
        except Exception as e:
            logger.error(f"Kubernetes API connection check failed: {e}")
            return False


# 全域客戶端實例
k8s_client = KubernetesClient()
