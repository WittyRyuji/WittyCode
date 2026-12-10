# 桌面词表 · zh-CN
# 一行一条 key: "JSON 字符串"；{name} 是命名参数。翻译时保留键和参数，只改值。

# 用户数据与安装
data.invalid_layout: "无法确认当前用户数据目录。"
data.copy_conflict: "新目录中已有数据与原始数据不一致。"
data.changed_before_commit: "切换前用户数据发生了变化。"
installer.launch_error: "安装或启动失败：{detail}"
installer.unpacked: "程序文件已释放。"

# Fusion
fusion.drive_unavailable: "Fusion Drive 暂不可用；委派仍可继续。"

# Fusion 工单六个操作的界面状态（3.10）
fusion.plan.planning: "正在计划"
fusion.plan.replanning: "重新计划"
fusion.plan.done: "完成"
fusion.plan.updating: "更新计划"
fusion.task.join: "任务排序"
fusion.task.budget.estimating: "正在计算预算"
fusion.task.budget.reestimating: "正在重算预算"
fusion.task.push: "启动任务"
fusion.task.resume: "继续任务"
fusion.task.get_result: "获取返回"

# 结构化错误
error.app.internal: "应用内部错误"
error.app.host.disconnected: "桌面服务已断开"
error.app.host.start_failed: "桌面启动失败"
error.harness.loop.internal: "自有循环内部错误"
error.harness.request.not_sent: "推理请求尚未发出"
error.harness.request.failed: "推理请求失败"
error.harness.checkpoint.write_failed: "无法保存检查点"
error.fusion.restore.state: "无法恢复 Fusion 状态"
error.fusion.restore.expert_record: "无法恢复 Fusion 专家记录"
error.fusion.restore.budget: "无法恢复 Fusion 用量检查点"
error.fusion.restore.policy: "无法恢复 Fusion 策略"
error.fusion.restore.ledger: "无法恢复 Fusion 计划或分配账本"
error.fusion.restore.mode: "存档的 Fusion 模式与当前会话不一致"
error.fusion.restore.main_model: "存档的 Fusion 主模型与当前会话不一致"
error.fusion.restore.owner: "无法恢复 Fusion 归属或用量检查点"
error.fusion.store.migration_failed: "Fusion 工单库迁移失败"
error.fusion.order.lost_run: "专家执行已中断"
error.fusion.observer.repeat: "专家因连续重复调用而暂停"
error.fusion.observer.stuck: "专家因工作停滞而暂停"
error.fusion.seat.no_eligible_affinity: "没有符合所选身份的可用专家席位"
error.fusion.detail.protocol: "取证回复不符合请求协议"
error.fusion.detail.inference: "取证请求失败"
error.acp.auth.required: "原生后端需要登录"
error.acp.prompt.no_report: "原生后端结束时未提交报告"
error.acp.connection.failed: "原生后端连接失败"
error.budget.steps: "专家本轮已用完步数额度"
error.budget.seconds: "专家本轮已用完时间额度"
error.budget.tokens: "已达到用户指定的 Token 上限"
