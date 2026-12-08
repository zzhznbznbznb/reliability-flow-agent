# 离散事件仿真 Runtime（Phase 3）

## 1. 模块结构

```text
app/simulation/
  config.py     仿真参数与集中安全上限
  models.py     事件、设备结果、可靠性抽样、仿真结果
  errors.py     验证错误和运行错误
  rng.py        每设备独立随机流派生
  engine.py     离散事件引擎
app/api/
  simulation_routes.py  仿真 HTTP API
```

Runtime 只消费已经验证并保存的 `ProcessDocument` 和与其精确绑定的
`ReliabilityDocument`。Runtime 不修改两个 IR，也不把可靠性参数写回 Process IR。

## 2. 核心数据结构

实体运行状态 `_EntityRuntime`：

- `entity_id`
- `current_node_id`
- `current_status`
- `node_enter_time`
- `node_elapsed_time`
- `failure_count`
- `repair_count`
- `ever_failed`
- `currently_failed`
- `attributes`
- `node_visits`
- `history`
- `pending_completion_time`
- 独立可靠性 RNG
- 独立业务 RNG

仿真事件 `SimulationEvent`：

```json
{
  "seq": 12,
  "time": 2.0,
  "event_type": "reliability_sample",
  "entity_id": "entity_0001",
  "node_id": "operation",
  "data": {}
}
```

可靠性抽样 `ReliabilitySample` 单独保存为结构化列表，同时作为
`reliability_sample` 事件写入该设备历史。

## 3. 事件推进

- 使用 `heapq` 事件队列，键为 `(time, scheduling_order, kind, entity_id, node_id, token)`。
- 同一时刻事件按调度顺序稳定处理，不使用集合遍历决定结果。
- 设备创建后按实体 ID 顺序在 `simulation_start` 调度 start 事件。
- task 节点进入后调度完成事件；start、decision、end 在同一时刻立即完成。
- 多设备共享一个事件队列，但状态、历史、计数器和 RNG 全部独立。
- 当队列头时间超过 `simulation_end` 时停止主循环，并处理当前 task 的部分暴露。

## 4. 节点执行语义

- 进入任意节点：递增访问次数，应用 `status_on_enter` 和 `on_enter`。
- task：
  - 普通任务（运输、装舰、下舰等）`duration` 为空时按零耗时立即完成，不推进仿真时间。
  - 测试节点未配置 `test_time` 时按零耗时立即完成；配置了 `test_time` 时按测试时间推进。
  - 维修节点和贮存/值班阶段内部活动必须配置 `duration`，并按该时间推进。
  - 若该节点参与可靠性计算，按所选 `failure_sampling` 模式抽样。
  - 故障时不再执行业务 outcomes 和 `on_complete`，直接走故障处理。
  - 无故障时抽样业务 outcomes，再应用 `on_complete` 和 `status_on_complete`。
- decision：立即完成，按优先级选择匹配的 conditional 出口，否则使用 default。
- end：标记实体完成。
- 循环由 Process IR 回边表达，Runtime 使用 `guards.max_node_visits` 终止超限实体。

## 5. 可靠性抽样

`SimulationConfig.failure_sampling` 支持两种模式。

### time_to_failure（默认，时间驱动）

对 `participates=true` 且 `λ > 0` 的 task 节点，进入节点时抽样故障时刻：

```text
U 为可靠性随机流上的 [0, 1) 均匀随机数
T_failure = -ln(1 - U) / λ
故障时刻 = 节点进入时刻 + T_failure
```

- 若 `T_failure <= task.duration`，在故障时刻调度真实的 `failure_node` 事件，
  并在该时刻记录抽样、触发故障计数、进入 `failure` 出口及维修流程。
- 若 `T_failure > task.duration`，任务正常完成，完成后记录一次“存活”抽样。
- λ=0 时不发生故障，但仍按每设备每次访问记录一次存活抽样。
- 仿真结束前未完成的 task 记录部分暴露的存活抽样。
- 抽样记录包含 `failure_time`（实际故障时刻；未故障为 null）。
- 故障时刻不再被推迟到任务完成时记账。

### interval_end（Phase 3 兼容）

```text
R(Δt) = exp(-λΔt)
U >= R(Δt) 视为故障
```

- 在 task 完成时对完整暴露区间抽样。
- 故障在区间结束时刻记账，不估计区间内故障时刻。
- 用于需要与 Phase 3 历史实验保持一致语义的场景。

### 阶段累计暴露故障概率

阶段任务按 `reliability_step_effective` 循环抽样。每个时间步使用当前共享累计暴露时间：

```text
t = 步结束时的共享累计暴露时间
U ~ Uniform(0, 1)
指数：P_fail(t) = 1 - exp(-λ × t)
Weibull：P_fail(t) = 1 - exp(-((t/η)^β))
当 U < P_fail(t) 时发生故障
```

- 累计暴露时间越长，当前步的故障发生概率越大。
- 指数公式以用户确认的 `P_fail(t)=1-exp(-λt)` 为准，不替换为标准指数条件故障概率。
- Δt 使用 `length = min(step, duration - visit_elapsed)`，最后一步可以小于完整步长。
- λ 使用仿真单位解释；η 使用 `eta_unit` 换算到仿真单位。
- Weibull 使用 log 空间计算幂指数，并对极大指数做安全截断；概率始终限制在 `[0,1]`。
- 每次抽样记录 `step_failure_probability` 为当前累计故障概率，
  `probability_semantics="cumulative_exposure"`。

### 公共语义

- λ 的数值由 `lambda_unit` 解释，运行前必须与 `simulation_unit` 一致；
  Δt 使用 `simulation_unit`。
- η 的数值由 `eta_unit` 解释，运行前换算到 `simulation_unit`。
- 不参与节点不抽样。
- 每次抽样记录 entity_id、node_id、distribution、lambda/beta/eta、
  exposure_time、step_failure_probability、reliability_probability、
  random_value、failure_occurred、partial、failure_time。

### 时间单位与步长契约

- **仿真时间单位** `simulation_unit` 描述整个仿真的时间轴。
- **可靠性判断步长**由 `reliability_step` + `reliability_step_unit` 描述，
  是独立的抽样颗粒度概念，不随 `simulation_unit` 自动变化。
- 新配置默认 `reliability_step=1`、`reliability_step_unit="day"`，即无论项目
  使用 year、month 还是 day，默认每个仿真日判断一次。
- 运行时先按固定换算约定把步长换算到 `simulation_unit`，再用于阶段逐步抽样：
  - `1 day` → year：`1/365 year`
  - `1 day` → month：`1/30 month`
  - `1 day` → day：`1 day`
- 固定换算约定：`1 day = 24 hour`，`1 month = 30 day`，`1 year = 365 day`。
  不使用日历月份、闰年或变长月份。
- 旧实验或旧配置缺少步长追溯字段时，按原 `simulation_unit` 解释，并在
  `SimulationResult` 中记录
  `reliability_step_unit_source="legacy_simulation_unit"`，同时产生 warning。
  如新配置需要显式请求旧语义，可将 `reliability_step_unit` 设为 `null`。
  不得把历史年制 `reliability_step=1.0` 静默解释为 1 天。
- 阶段抽样仍保留 stepwise 算法，但每步使用当前累计暴露时间的故障概率。
  `runtime_semantic_version` 为 `stepwise-cumulative/2.0`。

### 部分暴露

仿真在 task 完成前结束时：

- 实际暴露时间 = `simulation_end - node_enter_time`。
- `time_to_failure` 模式记录存活抽样，设备保留在该节点。
- `interval_end` 模式执行区间抽样；若发生故障只记录故障计数，因为仿真已结束，
  不进入维修分支。
- 设备 `node_elapsed_time` 记录实际执行时间。

## 6. 随机数与可复现性

每个实体有两个独立随机流：

- `reliability`
- `business`

流种子：

```text
seed = int(SHA-256("rfa-sim/1|<base_seed>|<entity_id>|<stream>")[:16])
```

因此：

- 设备之间不共享 RNG 状态。
- 业务抽样与可靠性抽样互不影响。
- 相同 Process IR、Reliability IR、设备数量、仿真结束时间、随机种子和策略
  产生逐字段一致的结果。

## 7. 故障与维修

故障发生时：

1. `failure_count += 1`
2. `ever_failed = true`
3. `currently_failed = true`
4. 记录 `reliability_failure` 和 `node_failed`
5. 存在 failure 出口时进入故障处理流程并记录 `repair_started`
6. 没有 failure 出口时：
   - 默认策略 `require_failure_exit` 在仿真启动前拒绝运行。
   - `stop_entity` 策略只停止该设备，记录 `failure_without_exit`。

维修：

- 维修节点仍然由 Process IR 的 duration、status 和 effects 定义。
- 故障进入 failure 出口后标记维修待完成。
- 维修任务节点完成时结算一轮维修：
  - 增加 `repair_count`（若本轮没有显式 `increment_counter repair_count`）；
  - 记录 `repair_completed`；
  - 更新故障记录的 `repair_end_time`。
- `repair_completed` 表示维修任务完成；Runtime 默认在该时刻清除
  `currently_failed`，记录 `fault_cleared` 并设置 `fault_clear_time`。
- Process IR effects 仍可在维修任务前后设置状态；若维修完成时
  `currently_failed` 已被显式清除，同样记录 `fault_cleared`。
- `ever_failed`、`failure_count`、`repair_count` 和历史故障记录在维修完成后
  保留，不因 `currently_failed` 清除而清零。
- 阶段生命周期仍会在维修完成后进入检测节点；检测基于清除后的当前故障状态。
- `repair_path_finished` 只记录维修路径到达 end，不等同于维修成功或故障恢复。
- `ever_failed` 不会被任何状态效果重置。

### 阶段生命周期语义

对配置了 Reliability IR `stage` 模块、且子流程内只有一个测试模块和一个
维修节点的阶段子流程，Runtime 使用阶段生命周期路由：

- 阶段任务完成后进入测试；
- 测试通过：未设置子流程总时长时，贮存阶段退出到运输，值班阶段继续下一轮；
  设置总时长时，未到期返回阶段任务，到期退出子流程；
- 测试未通过：进入维修；
- 维修任务完成后重新测试；
- 阶段暴露时间为贮存和值班共享的累计值；一次只在实际阶段任务执行时增加；
- 检测和维修期间暂停累计；维修任务完成时只清零一次共享暴露时间；
- 贮存和值班阶段必须在子流程上配置 `total_duration`；正式仿真前参数检查会拒绝
  缺少阶段总时长的流程；
- 子流程设置 `total_duration` 时，达到总时长后按正常流程退出；
  若正在维修，则等待维修完成后退出；
- 处于开放的值班子流程中允许仿真结束时仍未完成，评价时归类为
  `ongoing`，不归类为 `unknown`。

## 8. 安全上限

集中定义在 `SimulationLimits`：

| 限额 | 默认值 |
|---|---|
| max_entities | 10,000 |
| max_events | 1,000,000 |
| max_node_visits | 1,000,000 |
| max_simulation_days | 365,000 |

Runtime 还使用 Process IR 的 `guards.max_node_visits`，取两者较小值。

异常场景：

- 无匹配出口或无法推进：运行错误。
- 事件队列为空但设备未完成：`simulation_stuck`。
- 循环访问超限：停止该设备并记录 `max_node_visits_exceeded`。
- 事件上限：`max_events_exceeded`。

## 9. API

`POST /api/processes/{process_id}/simulate`

```json
{
  "process_version": 1,
  "entity_count": 10,
  "simulation_start": 0,
  "simulation_end": 30,
  "random_seed": 2026,
  "failure_policy": "require_failure_exit",
  "failure_sampling": "time_to_failure"
}
```

- `process_version` 可省略，默认最新版本。
- 时间窗口支持三种写法：
  - 只给 `simulation_end`：从 `simulation_start`（默认 0）执行到绝对结束时刻。
  - 给 `simulation_start + simulation_duration`：自动计算 `simulation_end`。
  - 同时给三者时必须满足 `simulation_end == simulation_start + simulation_duration`，否则返回 422。
- `failure_sampling`：`time_to_failure`（默认）或 `interval_end`。
- 只使用与该 Process IR 版本和内容哈希精确绑定的 Reliability IR。
- 缺少绑定可靠性配置返回 HTTP 409 `reliability_not_bound`。
- 配置或 IR 无效返回 HTTP 400 `simulation_invalid` 和 issue 列表。
- 运行上限错误返回 HTTP 400 及具体错误码。

响应包含：

- 流程与可靠性版本绑定。
- `runtime_semantic_version` 和 `failure_sampling`，用于标记结果语义。
- `simulation_start`、`simulation_end`、`simulation_duration`。
- 实体最终状态和每设备事件历史。
- 全量事件日志。
- 结构化可靠性抽样列表（含 `failure_time`）。
- 失败、完成、停止、事件和抽样计数。

## 嵌套流程执行（Runtime）

- Runtime 为每个实体维护 `scope_stack`。
- 进入 subprocess 节点时压栈并立即进入子流程 start；不额外消耗仿真时间。
- 子流程内部 task/decision/条件/循环按普通流程执行；维修节点和阶段活动 duration 推进全局仿真时间，普通任务和测试节点 duration 为空时按零耗时处理。
- 到达子流程 end 时弹栈，记录 `subprocess_completed` 和块的 `node_completed`，再按父连接的 `subflow_exit` 返回父流程。
- 父连接为 failure 时记录异常出口，并进入父流程维修/异常目标。
- 事件包含 `scope` 和 `depth`；内部 task 的可靠性抽样包含 `scope_path`。
- 内部 task 的可靠性、故障出口、维修和状态恢复沿用现有 Runtime 语义。
- 相同模型、种子和配置下嵌套执行结果可复现；前端展开状态不影响 Runtime。
