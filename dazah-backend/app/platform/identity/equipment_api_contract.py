"""设备历史 HTTP 入口的下线清单和管理员兼容登记。"""

EQUIPMENT_API_PREFIX = "/api/v1/equipment"

# 生产调用核查后保留的只读入口。工作台的接口由页面权限策略独立登记。
_DEPRECATED_ADMIN_GET_PATHS = (
    # 备件采购建议
    "/spare-parts/purchase-suggestions",
    "/spare-parts/purchase-suggestions/labor-rates",
    # 备件
    "/spare-parts",
    "/spare-parts/{spare_part_id}",
    "/spare-parts/{spare_part_id}/stock",
    # 故障代码
    "/maintenance/failure-codes/symptoms/{code_id}",
    "/maintenance/failure-codes/causes",
    "/maintenance/failure-codes/causes/{code_id}",
    "/maintenance/failure-codes/actions",
    "/maintenance/failure-codes/actions/{code_id}",
    # 维修成本
    "/maintenance/work-orders/cost-report",
    # 旧工单
    "/maintenance/work-orders",
    "/maintenance/work-orders/{work_order_id}",
    "/maintenance/work-orders/{work_order_id}/events",
    "/maintenance/work-orders/{work_order_id}/materials",
    # 校准
    "/maintenance/calibration/plans/overdue",
    "/maintenance/calibration/plans/{plan_id}",
    "/maintenance/calibration/records/{record_id}",
    # 保养计划
    "/maintenance/plans",
    "/maintenance/plans/{plan_id}",
    # 工单图片
    "/maintenance/work-orders/{work_order_id}/images",
    "/maintenance/work-orders/{work_order_id}/images/{image_id}/file",
    # 维修人员清单
    "/maintenance/staff/maintainers",
    # 维修人员和角色
    "/personnel/roles/{role_id}",
    "/personnel/candidates",
    "/personnel/{personnel_id}",
    # 设备健康档案
    "/health/equipment/{equipment_id}",
    "/health/board",
    "/health/repair-profile/{equipment_id}",
    "/health/monthly-reports",
    "/health/monthly-reports/{report_month}",
    # 维修知识案例
    "/repair-knowledge/cases",
    # 车间管理
    "/workshops/all",
)

EQUIPMENT_DEPRECATED_ADMIN_ROUTES = frozenset(
    ("GET", f"{EQUIPMENT_API_PREFIX}{path}") for path in _DEPRECATED_ADMIN_GET_PATHS
)

# 按方法和模板移除旧 HTTP 入口。带和不带尾斜杠的路径分别处理。
_RETIRED_METHOD_PATHS = (
    # 分类和位置维护
    ("POST", "/categories"),
    ("GET", "/categories/{category_id}"),
    ("PUT", "/categories/{category_id}"),
    ("DELETE", "/categories/{category_id}"),
    ("POST", "/locations"),
    ("GET", "/locations/{location_id}"),
    ("PUT", "/locations/{location_id}"),
    ("DELETE", "/locations/{location_id}"),
    # 备件采购建议
    ("POST", "/spare-parts/purchase-suggestions/scan"),
    ("PUT", "/spare-parts/purchase-suggestions/{suggestion_id}/qty"),
    ("POST", "/spare-parts/purchase-suggestions/submit"),
    ("POST", "/spare-parts/purchase-suggestions/{suggestion_id}/arrival"),
    ("POST", "/spare-parts/purchase-suggestions/{suggestion_id}/cancel"),
    ("POST", "/spare-parts/purchase-suggestions/labor-rates"),
    ("PUT", "/spare-parts/purchase-suggestions/labor-rates/{rate_id}"),
    ("DELETE", "/spare-parts/purchase-suggestions/labor-rates/{rate_id}"),
    # 备件
    ("POST", "/spare-parts/"),
    ("POST", "/spare-parts"),
    ("GET", "/spare-parts/"),
    ("GET", "/spare-parts/stock/warnings"),
    ("PUT", "/spare-parts/{spare_part_id}"),
    ("DELETE", "/spare-parts/{spare_part_id}"),
    ("POST", "/spare-parts/{spare_part_id}/stock/inbound"),
    ("POST", "/spare-parts/{spare_part_id}/stock/adjust"),
    # 故障代码
    ("POST", "/maintenance/failure-codes/symptoms"),
    ("PUT", "/maintenance/failure-codes/symptoms/{code_id}"),
    ("DELETE", "/maintenance/failure-codes/symptoms/{code_id}"),
    ("POST", "/maintenance/failure-codes/causes"),
    ("PUT", "/maintenance/failure-codes/causes/{code_id}"),
    ("DELETE", "/maintenance/failure-codes/causes/{code_id}"),
    ("POST", "/maintenance/failure-codes/actions"),
    ("PUT", "/maintenance/failure-codes/actions/{code_id}"),
    ("DELETE", "/maintenance/failure-codes/actions/{code_id}"),
    # 维修成本
    ("PUT", "/maintenance/work-orders/{work_order_id}/external-cost"),
    # 旧工单
    ("PUT", "/maintenance/work-orders/{work_order_id}"),
    ("GET", "/maintenance/work-orders/"),
    ("GET", "/maintenance/work-orders/statistics"),
    ("GET", "/maintenance/work-orders/efficiency"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/assign"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/transfer"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/start"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/complete"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/verify"),
    ("PUT", "/maintenance/work-orders/{work_order_id}/close"),
    ("DELETE", "/maintenance/work-orders/{work_order_id}"),
    ("POST", "/maintenance/work-orders/{work_order_id}/materials"),
    # 校准
    ("POST", "/maintenance/calibration/plans"),
    ("GET", "/maintenance/calibration/plans"),
    ("PUT", "/maintenance/calibration/plans/{plan_id}"),
    ("DELETE", "/maintenance/calibration/plans/{plan_id}"),
    ("POST", "/maintenance/calibration/records"),
    ("GET", "/maintenance/calibration/records"),
    # 保养计划
    ("POST", "/maintenance/plans/"),
    ("POST", "/maintenance/plans"),
    ("GET", "/maintenance/plans/"),
    ("GET", "/maintenance/plans/overdue"),
    ("PUT", "/maintenance/plans/{plan_id}"),
    ("DELETE", "/maintenance/plans/{plan_id}"),
    # 旧巡检任务
    ("POST", "/maintenance/inspection-templates/complete/{work_order_id}"),
    # 工单图片
    ("DELETE", "/maintenance/work-orders/{work_order_id}/images/{image_id}"),
    # 旧工单认领
    ("PUT", "/maintenance/work-orders/{work_order_id}/claim"),
    # 认领超时
    ("GET", "/maintenance/config/claim-timeout"),
    ("PUT", "/maintenance/config/claim-timeout"),
    # 维修人员和角色
    ("POST", "/personnel/roles"),
    ("GET", "/personnel/roles"),
    ("PUT", "/personnel/roles/{role_id}"),
    ("DELETE", "/personnel/roles/{role_id}"),
    ("POST", "/personnel"),
    ("GET", "/personnel"),
    ("PUT", "/personnel/{personnel_id}"),
    ("DELETE", "/personnel/{personnel_id}"),
    ("POST", "/personnel/{personnel_id}/roles"),
    ("PUT", "/personnel/{personnel_id}/roles"),
    ("POST", "/personnel/{personnel_id}/categories"),
    ("PUT", "/personnel/{personnel_id}/categories"),
    ("POST", "/personnel/refresh-feishu"),
    # 旧飞书巡检配置
    ("GET", "/inspection/feishu/config-list"),
    ("POST", "/inspection/feishu/apps"),
    ("PUT", "/inspection/feishu/apps/{app_id}"),
    ("DELETE", "/inspection/feishu/apps/{app_id}"),
    # 设备健康档案
    ("POST", "/health/repair-profile/{equipment_id}/refresh"),
    ("POST", "/health/snapshots/run"),
    ("POST", "/health/monthly-reports/generate"),
    # 维修知识案例
    ("POST", "/repair-knowledge/cases/{case_id}/verify"),
    ("POST", "/repair-knowledge/cases/{case_id}/dismiss"),
    ("POST", "/repair-knowledge/cases/{case_id}/use"),
    # 车间管理
    ("POST", "/workshops"),
    ("PUT", "/workshops/{code}"),
)

EQUIPMENT_RETIRED_API_ROUTES = frozenset(
    (method, f"{EQUIPMENT_API_PREFIX}{path}") for method, path in _RETIRED_METHOD_PATHS
)

# 拦截可能落入保留的动态路由或自动重定向的固定路径。
EQUIPMENT_RETIRED_LITERAL_ROUTES = frozenset(
    (method, path) for method, path in EQUIPMENT_RETIRED_API_ROUTES if "{" not in path
)
