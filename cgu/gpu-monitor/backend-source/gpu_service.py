"""
GPU 資源服務層
"""

from typing import List, Dict, Optional, Tuple, Any
from datetime import datetime
import asyncio
import logging
import threading
import time
from cachetools import TTLCache

from kubernetes import client

from .k8s_client import k8s_client
from .models import (
    GPUInfo, NodeGPUStatus, GPUDashboardResponse,
    PodDetail, ContainerInfo, NamespacePodsResponse
)
from .config import settings

logger = logging.getLogger(__name__)


class GPUService:
    """
    GPU 資源服務層
    
    職責：
    - 建構 GPU 儀表板資料
    - GPU 與 Pod 的匹配邏輯
    - 記憶體快取管理
    """
    
    def __init__(self):
        # 初始化 TTL 快取
        self.cache = TTLCache(maxsize=100, ttl=settings.CACHE_TTL)
        self._cache_lock = asyncio.Lock()
        self._build_lock = asyncio.Lock()
        self._background_task: Optional[asyncio.Task] = None
        self._last_failure: Tuple[float, Optional[Exception]] = (0.0, None)  # 最近一次抓取失敗的時間與原因
        self._gpu_metrics_history: Dict[Tuple[str, str, str, int], List[Dict[str, Any]]] = {}
        self._history_lock = threading.Lock()
    
    async def build_gpu_dashboard(self, use_cache: bool = True) -> GPUDashboardResponse:
        """
        建構完整的 GPU 儀表板資料
        
        Args:
            use_cache: 是否使用快取
            
        Returns:
            GPUDashboardResponse: 儀表板資料
        """
        cache_key = "gpu_dashboard"
        
        # 檢查快取
        if use_cache and cache_key in self.cache:
            logger.debug("Returning cached GPU dashboard data")
            return self.cache[cache_key]
        
        # 同一時間只允許一份抓取：避免快取過期時，每個請求各抓一次全部資料而耗盡記憶體
        started_waiting = time.monotonic()
        async with self._build_lock:
            if use_cache and cache_key in self.cache:
                return self.cache[cache_key]
            # 排隊期間那次抓取失敗了：直接共用結果，不要每個人再各等一次逾時
            # 不要把例外存進區域變數：新的例外會經由 traceback 留住它，連續失敗時一個串一個，記憶體只增不減
            if self._last_failure[1] is not None and self._last_failure[0] >= started_waiting:
                raise self._last_failure[1]
            # 鎖是先到先得，走到這裡時該共用的人都拿到了；先放掉上次失敗留住的資料再抓
            self._last_failure = (0.0, None)
            try:
                return await self._fetch_gpu_dashboard(cache_key)
            except Exception as e:
                self._last_failure = (time.monotonic(), e)
                raise
    
    async def _fetch_gpu_dashboard(self, cache_key: str) -> GPUDashboardResponse:
        """實際抓取並建構儀表板資料（呼叫端須持有 _build_lock）"""
        try:
            # 獲取 GPU 節點和使用 GPU 的 pods
            logger.info("Fetching GPU resources from Kubernetes API")
            gpu_nodes = await asyncio.to_thread(k8s_client.get_gpu_nodes)
            gpu_pods = await asyncio.to_thread(k8s_client.get_pods_using_gpus)
            
            # 會查詢 Prometheus，放到執行緒以免卡住事件迴圈（含健康檢查）
            node_statuses = await asyncio.to_thread(self._build_node_statuses, gpu_nodes, gpu_pods)
            
            # 計算彙總統計
            dashboard_data = self._aggregate_dashboard_data(node_statuses)
            
            # 更新快取
            async with self._cache_lock:
                self.cache[cache_key] = dashboard_data
            
            logger.info(f"GPU dashboard data built successfully: {dashboard_data.total_nodes} nodes, {dashboard_data.total_gpus} GPUs")
            return dashboard_data
            
        except Exception as e:
            logger.error(f"Failed to build GPU dashboard: {e}")
            raise
    
    def _build_node_statuses(
        self,
        gpu_nodes: List[client.V1Node],
        gpu_pods: List[client.V1Pod]
    ) -> List[NodeGPUStatus]:
        """為每個節點匹配 GPU（在執行緒中執行）"""
        pods_by_node = self._group_pods_by_node(gpu_pods)
        with self._history_lock:
            node_statuses = [
                self._match_pods_to_gpus(node, pods_by_node.get(node.metadata.name, []))
                for node in gpu_nodes
            ]
            self._prune_gpu_metrics_history()
        return node_statuses
    
    def _group_pods_by_node(self, pods: List[client.V1Pod]) -> Dict[str, List[client.V1Pod]]:
        """
        按節點分組 pods
        
        Args:
            pods: Pod 列表
            
        Returns:
            Dict[str, List[V1Pod]]: 節點名稱到 Pod 列表的映射
        """
        pods_by_node = {}
        
        for pod in pods:
            node_name = pod.spec.node_name
            if node_name:
                if node_name not in pods_by_node:
                    pods_by_node[node_name] = []
                pods_by_node[node_name].append(pod)
        
        return pods_by_node
    
    def _match_pods_to_gpus(
        self,
        node: client.V1Node,
        pods_on_node: List[client.V1Pod]
    ) -> NodeGPUStatus:
        """
        將節點上的 pods 映射到 GPU，並獲取 GPU 使用率資訊
        
        算法：
        1. 獲取節點總 GPU 數（從 node.status.capacity）
        2. 創建 GPU 列表（所有初始為 available）
        3. 遍歷該節點上的 pods
        4. 對於每個請求 GPU 的 pod：
           - 提取 GPU requests 數量
           - 按順序分配到可用的 GPU
           - 標記 GPU 為 allocated
           - 如果 pod 是 Running 狀態，嘗試獲取 GPU 使用率
        5. 返回節點 GPU 狀態
        
        Args:
            node: Kubernetes 節點對象
            pods_on_node: 該節點上的 Pod 列表
            
        Returns:
            NodeGPUStatus: 節點 GPU 狀態
        """
        node_name = node.metadata.name
        total_gpus = int(node.status.capacity.get(settings.GPU_RESOURCE_NAME, 0))
        
        # 初始化 GPU 列表（所有 GPU 初始為未分配）
        gpus = [
            GPUInfo(gpu_index=i, allocated=False)
            for i in range(total_gpus)
        ]
        
        # 匹配 pods 到 GPU 並獲取使用率
        gpu_index = 0
        for pod in pods_on_node:
            # 只處理 Running 或 Pending 狀態的 pods
            if pod.status.phase not in ['Running', 'Pending']:
                continue
            
            gpu_requests = k8s_client.get_pod_gpu_requests(pod)
            if gpu_requests > 0:
                # 獲取 GPU 使用率資訊（僅針對 Running 狀態的 pods）
                gpu_metrics = None
                if pod.status.phase == 'Running':
                    try:
                        gpu_metrics = k8s_client.get_gpu_metrics_from_pod(
                            namespace=pod.metadata.namespace,
                            pod_name=pod.metadata.name
                        )
                        if gpu_metrics:
                            logger.debug(f"Got GPU metrics for {pod.metadata.namespace}/{pod.metadata.name}")
                    except Exception as e:
                        logger.warning(f"Failed to get GPU metrics for {pod.metadata.namespace}/{pod.metadata.name}: {e}")
                
                # 分配 GPU
                for i in range(gpu_requests):
                    if gpu_index < total_gpus:
                        gpus[gpu_index].allocated = True
                        gpus[gpu_index].namespace = pod.metadata.namespace
                        gpus[gpu_index].pod_name = pod.metadata.name
                        gpus[gpu_index].pod_uid = pod.metadata.uid
                        gpus[gpu_index].gpu_requests = gpu_requests
                        
                        metric_key = (
                            node_name,
                            pod.metadata.namespace,
                            pod.metadata.uid,
                            i  # pod 內的第幾張；不能用節點上的序號，別的 pod 增減時會跟著移動
                        )
                        metric = gpu_metrics[i] if gpu_metrics and i < len(gpu_metrics) else None

                        # 如果有最新使用率資訊就記錄樣本；沒有最新樣本時仍用歷史樣本回填平均值
                        if metric:
                            self._record_gpu_metric_sample(metric_key, metric)
                        average_metrics = self._get_average_gpu_metrics(metric_key)

                        if metric or average_metrics.get('utilization_gpu') is not None or average_metrics.get('utilization_memory') is not None:
                            latest_metric = metric or self._get_latest_gpu_metric(metric_key) or {}

                            gpus[gpu_index].gpu_name = latest_metric.get('name')
                            gpus[gpu_index].utilization_gpu = average_metrics.get('utilization_gpu')
                            gpus[gpu_index].utilization_memory = average_metrics.get('utilization_memory')
                            gpus[gpu_index].memory_used = latest_metric.get('memory_used')
                            gpus[gpu_index].memory_total = latest_metric.get('memory_total')
                            gpus[gpu_index].temperature = latest_metric.get('temperature')
                            gpus[gpu_index].power_draw = latest_metric.get('power_draw')
                            gpus[gpu_index].power_limit = latest_metric.get('power_limit')
                        
                        gpu_index += 1
                    else:
                        logger.warning(
                            f"GPU allocation overflow on node {node_name}: "
                            f"pod {pod.metadata.namespace}/{pod.metadata.name} requests {gpu_requests} GPUs"
                        )
        
        # 計算已使用的 GPU 數量
        used_count = sum(1 for g in gpus if g.allocated)
        
        return NodeGPUStatus(
            node_name=node_name,
            total_gpus=total_gpus,
            used_gpus=used_count,
            gpus=gpus
        )

    def _record_gpu_metric_sample(
        self,
        metric_key: Tuple[str, str, str, int],
        metric: Dict[str, Any]
    ) -> None:
        """記錄 GPU 使用率樣本"""
        sample = {
            'timestamp': time.time(),
            'name': metric.get('name'),
            'utilization_gpu': metric.get('utilization_gpu'),
            'utilization_memory': metric.get('utilization_memory'),
            'memory_used': metric.get('memory_used'),
            'memory_total': metric.get('memory_total'),
            'temperature': metric.get('temperature'),
            'power_draw': metric.get('power_draw'),
            'power_limit': metric.get('power_limit'),
        }

        self._gpu_metrics_history.setdefault(metric_key, []).append(sample)

    def _get_valid_samples(self, metric_key: Tuple[str, str, str, int]) -> List[Dict[str, Any]]:
        """取得仍在平均視窗內的樣本；Prometheus 長時間失效時，過期的資料不會再顯示"""
        cutoff = time.time() - settings.GPU_METRICS_AVERAGE_WINDOW_SECONDS
        return [
            sample
            for sample in self._gpu_metrics_history.get(metric_key, [])
            if sample.get('timestamp', 0) >= cutoff
        ]

    def _prune_gpu_metrics_history(self) -> None:
        """清除平均視窗外的歷史資料，避免記憶體無限成長（每次刷新做一次）"""
        for key in list(self._gpu_metrics_history):
            valid_samples = self._get_valid_samples(key)
            if valid_samples:
                self._gpu_metrics_history[key] = valid_samples
            else:
                del self._gpu_metrics_history[key]

    def _get_average_gpu_metrics(
        self,
        metric_key: Tuple[str, str, str, int]
    ) -> Dict[str, Optional[int]]:
        """取得 GPU 使用率與 GPU 記憶體使用率在設定視窗內的平均值"""
        samples = self._get_valid_samples(metric_key)

        def average_metric(field_name: str) -> Optional[int]:
            values = [
                sample[field_name]
                for sample in samples
                if sample.get(field_name) is not None
            ]
            if not values:
                return None
            return round(sum(values) / len(values))

        return {
            'utilization_gpu': average_metric('utilization_gpu'),
            'utilization_memory': average_metric('utilization_memory'),
        }

    def _get_latest_gpu_metric(
        self,
        metric_key: Tuple[str, str, str, int]
    ) -> Optional[Dict[str, Any]]:
        """取得平均視窗內最新一筆 GPU 指標，供瞬時欄位在暫時取不到 nvidia-smi 時回填"""
        samples = self._get_valid_samples(metric_key)
        if not samples:
            return None
        return max(samples, key=lambda sample: sample.get('timestamp', 0))
    
    def _aggregate_dashboard_data(
        self,
        node_statuses: List[NodeGPUStatus]
    ) -> GPUDashboardResponse:
        """
        彙整儀表板資料
        
        Args:
            node_statuses: 節點 GPU 狀態列表
            
        Returns:
            GPUDashboardResponse: 儀表板回應
        """
        total_nodes = len(node_statuses)
        total_gpus = sum(n.total_gpus for n in node_statuses)
        used_gpus = sum(n.used_gpus for n in node_statuses)
        idle_gpus = total_gpus - used_gpus
        
        return GPUDashboardResponse(
            nodes=node_statuses,
            total_nodes=total_nodes,
            total_gpus=total_gpus,
            used_gpus=used_gpus,
            idle_gpus=idle_gpus,
            timestamp=datetime.utcnow().isoformat()
        )
    
    async def get_node_gpu_status(self, node_name: str) -> Optional[NodeGPUStatus]:
        """
        獲取指定節點的 GPU 狀態
        
        Args:
            node_name: 節點名稱
            
        Returns:
            Optional[NodeGPUStatus]: 節點 GPU 狀態，如果不存在則返回 None
        """
        dashboard = await self.build_gpu_dashboard()
        
        for node_status in dashboard.nodes:
            if node_status.node_name == node_name:
                return node_status
        
        return None
    
    async def get_namespace_pods(
        self,
        namespace: str,
        include_non_gpu: bool = False
    ) -> NamespacePodsResponse:
        """
        獲取指定 namespace 下的 Pods
        
        Args:
            namespace: Namespace 名稱
            include_non_gpu: 是否包含不使用 GPU 的 pods
            
        Returns:
            NamespacePodsResponse: Namespace pods 回應
        """
        try:
            pods = await asyncio.to_thread(k8s_client.get_pods_by_namespace, namespace)
            pod_details = []
            total_gpu_requests = 0
            
            for pod in pods:
                gpu_requests = k8s_client.get_pod_gpu_requests(pod)
                
                # 根據 include_non_gpu 參數過濾
                if not include_non_gpu and gpu_requests == 0:
                    continue
                
                gpu_limits = k8s_client.get_pod_gpu_limits(pod)
                total_gpu_requests += gpu_requests
                
                # 提取容器資訊
                containers = []
                if pod.spec and pod.spec.containers:
                    for container in pod.spec.containers:
                        container_gpu_req = 0
                        container_gpu_lim = 0
                        
                        if container.resources:
                            if container.resources.requests:
                                container_gpu_req = int(
                                    container.resources.requests.get(settings.GPU_RESOURCE_NAME, 0)
                                )
                            if container.resources.limits:
                                container_gpu_lim = int(
                                    container.resources.limits.get(settings.GPU_RESOURCE_NAME, 0)
                                )
                        
                        containers.append(ContainerInfo(
                            name=container.name,
                            image=container.image or "",
                            gpu_requests=container_gpu_req,
                            gpu_limits=container_gpu_lim
                        ))
                
                # 建立 PodDetail
                pod_detail = PodDetail(
                    pod_name=pod.metadata.name,
                    namespace=pod.metadata.namespace,
                    node_name=pod.spec.node_name or "",
                    status=pod.status.phase or "Unknown",
                    phase=pod.status.phase or "Unknown",
                    created_at=pod.metadata.creation_timestamp,
                    gpu_requests=gpu_requests,
                    gpu_limits=gpu_limits,
                    containers=containers,
                    labels=pod.metadata.labels or {},
                    annotations=pod.metadata.annotations or {}
                )
                pod_details.append(pod_detail)
            
            return NamespacePodsResponse(
                namespace=namespace,
                pods=pod_details,
                total_pods=len(pod_details),
                total_gpu_requests=total_gpu_requests
            )
            
        except Exception as e:
            logger.error(f"Failed to get pods for namespace {namespace}: {e}")
            raise
    
    def start_background_refresh(self):
        """啟動背景刷新任務"""
        if settings.ENABLE_BACKGROUND_REFRESH and not self._background_task:
            self._background_task = asyncio.create_task(self._background_refresh_loop())
            logger.info("Background refresh task started")
    
    async def _background_refresh_loop(self):
        """背景刷新循環"""
        while True:
            try:
                await asyncio.sleep(settings.BACKGROUND_REFRESH_INTERVAL)
                logger.debug("Running background refresh")
                await self.build_gpu_dashboard(use_cache=False)
            except asyncio.CancelledError:
                logger.info("Background refresh task cancelled")
                break
            except Exception as e:
                logger.error(f"Error in background refresh: {e}")
    
    def stop_background_refresh(self):
        """停止背景刷新任務"""
        if self._background_task:
            self._background_task.cancel()
            self._background_task = None
            logger.info("Background refresh task stopped")


# 全域服務實例
gpu_service = GPUService()
