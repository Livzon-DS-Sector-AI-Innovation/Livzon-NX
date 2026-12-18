# 模块变更的审查责任

[变更范围](../.github/scripts/change_scope.py) · [测试映射](../.ci/test-impact-policy.toml) · [依赖边界](../scripts/check_agent_boundaries.py) · [合并门禁](../.github/scripts/ci_gate.py)

文件匹配只能证明有关联测试变动。审查人仍需判断断言能否发现业务回归。新代码根目录、测试框架或交付物由 Owners 复核覆盖范围。

分支保护由仓库管理员维护。目标分支禁用直接推送、强推和管理员绕过，要求最新主线、代码所有者审批、新提交撤销旧批准及 `CI Gate` 成功。仓库文件无法证明远端设置已生效。
