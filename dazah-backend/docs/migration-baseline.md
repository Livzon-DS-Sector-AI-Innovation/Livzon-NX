# 迁移历史

团队曾考虑压缩迁移链。已有环境依赖原 revision，重写会让部署失去可核对的升级起点。若重新考虑，决策前需要现有环境清单、数据保留和回滚方案，以及隔离验证结果。

[开发迁移入口](../../scripts/dev.ps1) · [迁移检查与确认](../app/core/dev_migration.py) · [回归测试](../tests/unit/test_dev_migration_guard.py)
