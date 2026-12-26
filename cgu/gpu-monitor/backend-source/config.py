"""
配置管理
"""

from pydantic_settings import BaseSettings
from typing import List
import os


class Settings(BaseSettings):
    """應用配置"""
    
    # 應用基本設置
    APP_NAME: str = "GPU Monitor API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    
    # Kubernetes 配置
    USE_INCLUSTER_CONFIG: bool = True  # 是否使用集群內配置
    KUBECONFIG_PATH: str = os.path.expanduser("~/.kube/config")
    
    # 逾時（秒）。抓取期間其他請求都在等，兩次查詢加上 Prometheus 的總時間要低於 nginx 預設的 60 秒
    K8S_CONNECT_TIMEOUT: float = 3
    K8S_READ_TIMEOUT: float = 15  # 等待伺服器送出資料的時間，不是整個下載的時間
    
    # 快取設置
    CACHE_TTL: int = 10  # 快取生存時間（秒）
    ENABLE_BACKGROUND_REFRESH: bool = True  # 是否啟用背景刷新
    BACKGROUND_REFRESH_INTERVAL: int = 8  # 背景刷新間隔（秒）
    
    # CORS 配置
    CORS_ORIGINS: List[str] = ["*"]  # 允許的來源，生產環境應設置具體域名
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_ALLOW_METHODS: List[str] = ["*"]
    CORS_ALLOW_HEADERS: List[str] = ["*"]
    
    # API 配置
    API_V1_PREFIX: str = "/api/v1"
    
    # GPU 相關配置
    GPU_RESOURCE_NAME: str = "nvidia.com/gpu"  # GPU 資源名稱
    GPU_METRICS_AVERAGE_WINDOW_SECONDS: int = 3600  # GPU 使用率平均視窗（秒）
    PROMETHEUS_URL: str = "http://kube-prom-stack-kube-prome-prometheus.prometheus.svc.cluster.local:9090"
    
    class Config:
        env_file = ".env"
        case_sensitive = True


# 全域配置實例
settings = Settings()
