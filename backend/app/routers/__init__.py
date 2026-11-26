"""业务路由汇总：领域断点路由优先注册，通用资源路由兜底。"""
from __future__ import annotations

from app.routers import extract_domain, resource

# extract_domain 含 /api/record_extract/{id}/claim 等固定路径，
# 必须排在通配 /api/{module} 资源路由之前，否则会被动态路径抢先匹配。
ROUTERS = [extract_domain, resource]
