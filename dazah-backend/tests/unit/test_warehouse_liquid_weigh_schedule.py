"""液体过磅轮询任务已接入仓储调度。"""

from app.modules.warehouse.scheduled import liquid_weigh_poll_task


def test_liquid_weigh_poll_task_is_warehouse_interval() -> None:
    assert liquid_weigh_poll_task.name == "warehouse.liquid_weigh_poll"
    assert liquid_weigh_poll_task.module == "warehouse"
    assert liquid_weigh_poll_task.schedule.interval_seconds == 60
