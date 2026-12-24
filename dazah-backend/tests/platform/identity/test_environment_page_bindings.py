from app.platform.identity.menu_seed_data import SEED_MENUS
from app.platform.identity.page_policy import api_binding_for_route, get_page_definition


def test_environment_home_can_read_the_overview() -> None:
    binding = api_binding_for_route("GET", "/api/v1/environment/overview")
    assert binding is not None
    assert binding.page_keys == ("environment:home",)
    assert binding.permission == "query"


def test_monitoring_notifications_use_the_monitoring_page() -> None:
    binding = api_binding_for_route(
        "GET", "/api/v1/environment/monitoring/notifications"
    )
    assert binding is not None
    assert binding.page_keys == ("environment:monitoring",)
    assert binding.permission == "query"


def test_environment_menu_lists_monitoring_hazards_and_settings() -> None:
    environment = next(node for node in SEED_MENUS if node["key"] == "environment")
    children = {child["key"]: child for child in environment["children"]}
    assert children["monitoring"]["path"] == "/environment/monitoring"
    assert children["hazards"]["name"] == "环保隐患"
    assert children["hazards"]["path"] == "/environment/hazards"
    assert children["inspections"]["name"] == "设施巡查"
    assert children["inspections"]["path"] == "/environment/inspections"
    assert children["settings"]["path"] == "/environment/settings"


def test_hazard_reads_and_settings_writes_use_separate_pages() -> None:
    hazards = get_page_definition("environment:hazards")
    settings = get_page_definition("environment:settings")
    assert hazards is not None and hazards.route_path == "/environment/hazards"
    assert settings is not None
    for method, path in (
        ("GET", "/api/v1/environment/hazards/tabs"),
        ("GET", "/api/v1/environment/hazards/records"),
        ("GET", "/api/v1/environment/hazards/fields"),
        ("GET", "/api/v1/environment/hazards/people"),
        (
            "GET",
            "/api/v1/environment/hazards/records/{record_id}/attachments/content",
        ),
        (
            "GET",
            "/api/v1/environment/hazards/records/{record_id}/attachments/thumbnail",
        ),
    ):
        binding = api_binding_for_route(method, path)
        assert binding is not None
        assert binding.page_keys == ("environment:hazards",)
        assert binding.permission == "query"
    created = api_binding_for_route("POST", "/api/v1/environment/hazards/records")
    assert created is not None
    assert created.page_keys == ("environment:hazards",)
    assert created.permission == "operate"
    for method, path in (
        ("PUT", "/api/v1/environment/hazards/config"),
        ("POST", "/api/v1/environment/hazards/resolve"),
        ("POST", "/api/v1/environment/hazards/test"),
        ("POST", "/api/v1/environment/hazards/sync"),
    ):
        binding = api_binding_for_route(method, path)
        assert binding is not None
        assert binding.page_keys == ("environment:settings",)
        assert binding.permission == "operate"
        assert binding.sensitive_action == "sync_config"


def test_inspection_reads_and_settings_writes_use_separate_pages() -> None:
    inspections = get_page_definition("environment:inspections")
    assert inspections is not None
    assert inspections.route_path == "/environment/inspections"
    for method, path in (
        ("GET", "/api/v1/environment/inspections/tabs"),
        ("GET", "/api/v1/environment/inspections/records"),
        ("GET", "/api/v1/environment/inspections/series"),
        ("GET", "/api/v1/environment/inspections/analysis"),
        ("GET", "/api/v1/environment/inspections/notifications"),
    ):
        binding = api_binding_for_route(method, path)
        assert binding is not None
        assert binding.page_keys == ("environment:inspections",)
        assert binding.permission == "query"
    for method, path in (
        ("PUT", "/api/v1/environment/inspections/config"),
        ("POST", "/api/v1/environment/inspections/resolve"),
        ("POST", "/api/v1/environment/inspections/test"),
        ("POST", "/api/v1/environment/inspections/sync"),
    ):
        binding = api_binding_for_route(method, path)
        assert binding is not None
        assert binding.page_keys == ("environment:settings",)
        assert binding.permission == "operate"
        assert binding.sensitive_action == "sync_config"
