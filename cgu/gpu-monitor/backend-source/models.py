"""
Pydantic 資料模型定義
"""

from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


class GPUInfo(BaseModel):
    """GPU 基本信息"""
    gpu_index: int = Field(..., description="GPU 索引 (0, 1, 2, ...)")
    allocated: bool = Field(..., description="是否已分配")
    namespace: Optional[str] = Field(None, description="使用的 namespace")
    pod_name: Optional[str] = Field(None, description="使用的 pod 名稱")
    pod_uid: Optional[str] = Field(None, description="Pod UID")
    gpu_requests: int = Field(0, description="請求的 GPU 數量")
    
    # GPU 使用率資訊
    gpu_name: Optional[str] = Field(None, description="GPU 型號名稱")
    utilization_gpu: Optional[int] = Field(None, description="GPU 運算使用率 (%)")
    utilization_memory: Optional[int] = Field(None, description="GPU 記憶體使用率 (%)")
    memory_used: Optional[int] = Field(None, description="已使用記憶體 (MiB)")
    memory_total: Optional[int] = Field(None, description="總記憶體 (MiB)")
    temperature: Optional[int] = Field(None, description="GPU 溫度 (°C)")
    power_draw: Optional[float] = Field(None, description="當前功耗 (W)")
    power_limit: Optional[float] = Field(None, description="功耗上限 (W)")
    
    class Config:
        json_schema_extra = {
            "example": {
                "gpu_index": 0,
                "allocated": True,
                "namespace": "data-science",
                "pod_name": "jupyter-notebook-user1",
                "pod_uid": "abc123-def456",
                "gpu_requests": 1,
                "gpu_name": "Tesla V100-SXM2-16GB",
                "utilization_gpu": 85,
                "utilization_memory": 70,
                "memory_used": 11468,
                "memory_total": 16384,
                "temperature": 65,
                "power_draw": 250.5,
                "power_limit": 300.0
            }
        }


class NodeGPUStatus(BaseModel):
    """節點 GPU 狀態"""
    node_name: str = Field(..., description="節點名稱")
    total_gpus: int = Field(..., description="總 GPU 數")
    used_gpus: int = Field(..., description="已使用 GPU 數")
    gpus: List[GPUInfo] = Field(default_factory=list, description="GPU 詳細列表")


class ContainerInfo(BaseModel):
    """容器資訊"""
    name: str
    image: str
    gpu_requests: int = 0
    gpu_limits: int = 0


class PodDetail(BaseModel):
    """Pod 詳細資訊"""
    pod_name: str
    namespace: str
    node_name: str
    status: str
    phase: str
    created_at: datetime
    gpu_requests: int
    gpu_limits: int
    containers: List[ContainerInfo]
    labels: dict = Field(default_factory=dict)
    annotations: dict = Field(default_factory=dict)


class NamespacePodsResponse(BaseModel):
    """Namespace Pods 回應"""
    namespace: str
    pods: List[PodDetail]
    total_pods: int
    total_gpu_requests: int


class GPUDashboardResponse(BaseModel):
    """GPU 儀表板回應"""
    nodes: List[NodeGPUStatus]
    total_nodes: int
    total_gpus: int
    used_gpus: int
    idle_gpus: int
    timestamp: str = Field(..., description="最後更新時間")


class HealthResponse(BaseModel):
    """健康檢查回應"""
    status: str
    k8s_connected: bool
    version: str
    timestamp: datetime


class ErrorResponse(BaseModel):
    """錯誤回應"""
    error: dict = Field(..., description="錯誤詳情")
    
    class Config:
        json_schema_extra = {
            "example": {
                "error": {
                    "code": "KUBERNETES_API_ERROR",
                    "message": "Failed to connect to Kubernetes API",
                    "details": "Connection timeout after 30s",
                    "timestamp": "2026-02-12T15:30:00Z"
                }
            }
        }
