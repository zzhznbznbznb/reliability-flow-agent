# reliability-flow-agent 后端整体设计方案符合性审查

> 审查性质：只读静态审查 + 现有测试执行。未修改后端/前端源码、Process IR、Reliability IR、配置、历史实验 JSON；未创建新实验、未提交 Git。
>
> 审查对象：`app/simulation/`、`app/domain/`、`app/evaluation/`、`app/experiments/`、API 调用链、Process/Reliability IR 存储与绑定、现有自动化测试。
>
> 参考规则：本次审查以任务中列出的“最新确认规则”为准；仓库现有文档与实际实现若与该规则不同，会在报告中明确标出。

---

## 1. 总体结论

当前后端已经具备一条完整、可运行、可持久化的离散事件仿真链路：

- 实验创建 → 读取绑定版本的 Process/Reliability IR → 仿真前检查 → Runtime 执行 → 事件记录 → 指标评价 → 实验持久化；
- 贮存/值班子流程总时长、独立计时、内部任务循环、检测零耗时、维修耗时推进、暴露时间累计与维修后重置、三个最终指标、版本绑定和确定性随机流都有实际实现；
- 现有相关测试全部通过（本次执行了阶段生命周期、总时长、阶段可靠性、步长单位、评价、综合可靠性、装备保障流程等测试）。

但是，**当前后端不能判定为完全符合任务中列出的最新设计方案**。主要偏差是：

1. **阶段故障抽样公式存在实质性偏差**：当前阶段抽样不是标准指数生存 `exp(-λT)`，也不是按每步增量风险抽样；而是每一步用“新的随机数”去和“累计暴露对应的 R(t)”比较，导致多步任务的生存概率被严重低估、故障概率被严重高估。
2. **维修完成后没有直接返回任务，而是强制重新检测**：`repair → test` 是当前 Runtime 的固定路径；`readiness.py` 甚至把“维修后必须回到测试节点”写成了启动前校验规则。这与“维修完成直接返回贮存/值班任务，不再经过检测节点”明确冲突。
3. **维修完成本身不会清除故障状态**：默认情况下 `repair_completed` 只增加维修次数、记录维修结束时间、重置暴露时间，`currently_failed` 仍为 true；只有 Process IR 额外配置 `set_state currently_failed=false`，或者后续复检“未检出”时，才会把故障判为已修复。
4. **交付文档与本次规则不一致**：`docs/simulation-runtime.md` 明确写的是“维修任务完成后重新测试”；`docs/fault-lifecycle-technical-design.md` 又是 design-only，且其区间抽样/状态机并未在当前 Runtime 完全落地。当前实现与仓库文档之间也存在口径差异。
5. **若干边界口径需要确认**：已失效设备执行阶段任务时会跳过暴露抽样；任务中故障发生后暴露在故障步骤截止，而不是覆盖完整任务时长；同一阶段块再次进入时暴露状态是否应重置，代码没有显式处理。

因此结论是：

> **后端框架完整，但核心可靠性抽样与维修生命周期两条规则存在实现偏差，当前实验结果不能代表任务中预期的最新仿真机制。**

---

## 2. 设计要求与实际实现对照表

图例：

- **已实现且有证据**：代码路径明确，且有测试或事件记录支持；
- **部分实现**：主路径存在，但边界、口径或某类配置不完整；
- **未实现**：没有对应实现；
- **存在实现偏差**：有实现，但行为与要求不一致；
- **尚无法确认**：静态代码不能完全证明，或缺少运行时/测试证据。

### 2.1 故障抽样机制

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 每天进行一次故障判断 | **部分实现** | 阶段抽样默认按 1 天步长执行；`config.py:101-128` 默认 `reliability_step=1`、`reliability_step_unit="day"`，并换算到仿真单位。但普通 task 的 `time_to_failure` 是“每个任务访问抽一次”，`interval_end` 是“任务结束时抽一次”，并非全局每天判断。 |
| 年制、月制、天制均按每天判断，不随显示单位改变频率 | **已实现且有证据**（默认配置） | `config.py:30-59` 固定换算：1 day=24 hour、1 month=30 day、1 year=365 day；`config.py:121-128` 把默认 1 天换算到仿真单位；`tests/test_reliability_step_units.py:84-137` 覆盖 year/month/day 默认 1 天步长。显式配置其他 `reliability_step` 或旧版 `reliability_step_unit=None` 时可改变频率。 |
| λ 按有效暴露时间计算故障风险 | **存在实现偏差** | `time_to_failure` 路径正确：`engine.py:889-890` 使用 `-ln(1-U)/λ`；`interval_end` 路径正确：`engine.py:1786-1789` 使用 `exp(-λ×exposure)`。但阶段 stepwise 路径 `engine.py:1501-1515` 每一步用新的 U 与 `exp(-λ×累计暴露)` 比较，见第 5 节公式分析。 |
| 是否把 λ 直接当作每日故障概率 | **未发现** | 代码使用指数形式 `exp(-λt)`，不是 `failure = U < λ`。但阶段 stepwise 的实际每步失败概率约为 `1-exp(-λ×累计暴露)`，仍不是正确的“每日风险”。 |
| 时间步长、随机种子、边界处理 | **部分实现** | 每设备独立随机流：`rng.py:19-25`；任务完成与故障同刻时故障优先：`engine.py:893-906`；最大步数/事件数/访问数有上限；但 `>` 与 `>=` 在不同路径不完全一致（`engine.py:1515` vs `1789`），边界等号行为需统一确认。 |
| 设备进入下一阶段时故障累计状态按设计保留 | **部分实现/尚无法确认** | 阶段暴露按 `host_node_id` 存在 `_EntityRuntime.stage_exposure`（`engine.py:108`），同一阶段块内跨任务累计；不同阶段块使用不同 key，进入新块默认 0。若设计要求跨阶段全局累计，当前未实现；若设计要求每个阶段独立，当前符合。 |
| 故障累计状态在进入下一个阶段时不是无条件重新开始 | **部分实现** | 同一阶段块内保留；但离开子流程时 `_exit_subflow` 不清空 `stage_exposure`，同一块若再次进入是否应清零没有显式规则（`engine.py:908-964`）。 |

### 2.2 贮存与值班嵌套子流程

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 贮存、值班都有独立 `total_duration` | **已实现且有证据** | Process IR `ProcessSubflow.total_duration`：`process_ir.py:197-203`；v7 实验绑定中 `sub_storage=30.0`、`sub_duty=40.0`。 |
| 总时长从进入子流程时开始计算 | **已实现且有证据** | `_ScopeFrame.entry_time` 在 `engine.py:778-785` 记录；`_stage_total_reached` 使用 `time - frame.entry_time`：`engine.py:323-338`。 |
| 两个子流程分别计时、独立判断到期 | **已实现且有证据** | `scope_stack` 每层子流程独立 frame；`_stage_total_reached` 只查当前 block 的 frame。 |
| 内部任务单次时长与总时长相互独立 | **已实现且有证据** | 子流程 total_duration 与 task duration 是不同字段；`_effective_task_duration` 只读节点 duration/test_time：`engine.py:824-833`。 |
| 子流程循环正确运行 | **已实现且有证据** | 阶段生命周期 `_stage_lifecycle_target`：`engine.py:343-375`；测试 `tests/test_stage_total_duration.py:161-170`、`tests/test_stage_lifecycle_semantics.py`。 |
| 子流程到期后正确退出并返回父流程 | **已实现且有证据** | `total_duration_exit` / `total_duration_exit_after_repair`；`_exit_subflow`：`engine.py:908-1024`。 |
| 到期后不会错误地重新进入内部任务 | **已实现且有证据** | 测试通过且总时长退出通过阶段决策/维修完成检查；`tests/test_stage_total_duration.py:161-219`。 |
| 总持续时间与内部任务持续时间不混淆 | **已实现且有证据** | 总时长只用于 `_stage_total_reached`；任务 duration 只用于节点完成时间；两者独立。 |

### 2.3 故障累计状态

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 进入阶段任务时初始化累计状态 | **已实现且有证据** | `stage_exposure` 默认空 dict，首次读取默认 0：`engine.py:108`、`engine.py:1493`。 |
| 阶段任务重复执行时继续累计 | **已实现且有证据** | 阶段任务完成时 `entity.stage_exposure[host_node_id] = elapsed`：`engine.py:1575`；下一次任务 `exposure_start` 读取该值：`engine.py:1493`。 |
| 从任务进入检测时暂停累计并保留状态 | **已实现且有证据** | 检测节点不参与阶段抽样；`stage_exposure` 只在阶段任务完成时更新。 |
| 检测通过后恢复原累计状态 | **已实现且有证据** | 阶段生命周期 `test_passed_continue` 返回阶段任务：`engine.py:352-359`；暴露状态未重置。 |
| 检测失败进入维修，维修期间暂停累计 | **已实现且有证据** | 维修节点不是阶段任务，不更新 `stage_exposure`；只有 `repair_completed` 时重置。 |
| 维修完成后清零累计状态 | **已实现且有证据** | `engine.py:1395-1411`：`stage_exposure[block_id]=0.0` 并记录 `stage_exposure_reset`。 |
| 返回贮存/值班任务后从零重新累计 | **已实现且有证据** | 维修完成后暴露已清 0；下一次阶段任务 `exposure_start=0.0`，测试 `tests/test_stage_total_duration.py:173-193`。 |
| 不同设备之间状态不串用 | **已实现且有证据** | `stage_exposure` 是 `_EntityRuntime` 实例字段；每设备独立实体对象；RNG 也按 entity 派生。 |
| 维修完成时故障状态是否清除 | **未实现（默认）** | `repair_completed` 只处理维修计数/结束时间/暴露清零：`engine.py:1350-1411`；默认不设置 `currently_failed=False`。只有 Process IR `set_state currently_failed=false`（`engine.py:1270-1272`）或后续复检未检出时才会清除：`engine.py:1662-1684`。 |

### 2.4 检测与维修流程

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 检测通过直接返回当前阶段任务 | **已实现且有证据**（阶段有 total_duration 时） | `test_passed_continue` 目标为 stage_task：`engine.py:352-359`；测试 `tests/test_stage_total_duration.py:161-170`。无 total_duration 的 storage 走 `test_passed_exit`，这与“总是回任务”不同，但当前设计规则要求有 total_duration。 |
| 检测失败进入维修 | **已实现且有证据** | `stage_lifecycle_detected_fault`：`engine.py:349-351`；维修节点通过 failure/conditional 边进入。 |
| 维修完成清零故障累计时间 | **已实现且有证据** | 暴露清零：`engine.py:1395-1411`。 |
| 维修完成直接返回当前阶段任务 | **未实现/存在实现偏差** | `engine.py:364-374`：维修完成后若未到期，返回 `lifecycle.test_node_id`（重新检测），不是 stage_task。 |
| 维修完成后不得自动再次检测 | **未实现/存在实现偏差** | 同上；`readiness.py:292-306` 还强制要求“维修节点必须回到测试节点”。测试 `tests/test_stage_lifecycle_semantics.py:232-261` 明确断言 `stage_lifecycle_repair_task_completed_retest`。 |
| 检测零耗时 | **已实现且有证据**（可配置） | `_effective_task_duration`：`engine.py:824-833`；测试节点若 `test_time` 未设置且 duration=0，则 0；`tests/test_stage_total_duration.py:222-238`。若显式配置 `test_time>0`，检测会耗时并计入节点时间。 |
| 维修耗时推进仿真时间 | **已实现且有证据** | 维修是 task，按 duration 调度完成事件：`engine.py:799-819`。 |

### 2.5 子流程总时间与任务完成规则

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 总时间未到期，内部任务完成后继续循环 | **已实现且有证据** | 检测通过 `test_passed_continue` 返回 stage_task：`engine.py:352-359`。 |
| 总时间到期时停止启动新的内部任务 | **已实现且有证据** | 决策节点检查总时长后退出：`engine.py:352-357`；不会在到期后再进入任务。 |
| 到期时正在执行任务，先完成当前任务 | **已实现且有证据** | 任务完成事件按完整 duration 调度；决策节点在任务完成后才检查总时长：`engine.py:808-820`、`engine.py:343-375`；测试 `tests/test_stage_total_duration.py:161-170`。 |
| 到期时正在检测，正确处理检测结果 | **已实现（静态）** | 检测是 task，完成后进入 decision；`_stage_lifecycle_target` 在 decision 时判断是否到期：`engine.py:343-363`。正时长检测跨截止的运行时用例建议补充。 |
| 到期时正在维修，等待维修完成 | **已实现且有证据** | 维修完成后 `_stage_lifecycle_target` 检查 total 或 `stage_exit_after_repair` 后退出：`engine.py:364-374`；测试 `tests/test_stage_total_duration.py:196-219`。 |
| 维修完成后如果子流程已到期，直接退出而不是返回任务 | **已实现且有证据** | `total_duration_exit_after_repair`：`engine.py:366-373`；测试同上。 |
| 检测和维修耗时都计入子流程总持续时间 | **已实现且有证据** | `elapsed = time - frame.entry_time`：`engine.py:934`；子流程完成后记录该 elapsed；维修/检测都是 task 时间。 |
| 到期后重新进入内部任务 | **未发现** | 静态路径和测试均未发现；总时长检查先于重新进入任务。 |

### 2.6 时间推进机制

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 仿真时间单位与内部时间单位一致 | **已实现且有证据** | 所有节点 duration 与 simulation unit 同一时间轴；`config.py:30-59`；λ 单位必须与 simulation_unit 匹配：`engine.py:514-548`。 |
| 每日故障判断始终执行 | **部分实现** | 阶段 stepwise 每步执行；普通 task 的 `time_to_failure` 不是每日判断，而是每个任务一次抽样。若设计要求所有参与节点每日判断，则未实现。 |
| 任务耗时、检测处理、维修耗时正确推进时间 | **已实现且有证据** | task 完成事件在 `time+duration`：`engine.py:808-819`；零耗时检测同刻完成；维修 task 同样推进。 |
| 同一段时间是否重复/漏累计 | **未发现明显问题（静态）** | 事件队列按时间推进；partial exposure 在 `engine.py:2061-2117` 处理；已有 partial exposure 测试：`tests/test_simulation_runtime.py:233-290`、`1426-1447`。 |
| 任务跨越子流程截止时间的边界 | **已实现且有证据** | 任务完整完成后再决策；测试 `tests/test_stage_total_duration.py:161-170`。 |
| 时间到期、任务完成、故障发生的事件先后顺序 | **部分实现/需确认** | 同刻故障优先：`engine.py:893-906`；但阶段故障是在任务完成时批量抽样，`reliability_failure` 的 event time 是完成时刻，`failure_time` 可能是任务内部较早的 step 时间：`engine.py:1544-1586`。这与“精确故障发生时间”语义不同。 |

### 2.7 三个最终指标

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| 总体可靠性按设备是否曾经故障统计 | **已实现且有证据** | `evaluator.py:621-622`：`overall_reliability = 1 - ever_failed_count / n_total`。维修不会重置 `ever_failed`：`engine.py` 只在 `_register_failure` 置 true。 |
| 设备发生过故障后视为失效 | **已实现且有证据** | `ever_failed` 在 `_register_failure` 置 true：`engine.py:1434-1436`；没有在维修完成时重置。 |
| 维修后不会改变总体可靠性 | **已实现且有证据** | `repair_completed` 不修改 `ever_failed`；`_maybe_complete_repair` 只改 failure record/repair_count。 |
| 总体可靠性分子/分母 | **已实现且有证据** | 分子 = 从未故障设备数（`n_total - ever_failed_count`），分母 = `n_total`。 |
| 任务准备度按可用时间/总统计时间 | **已实现且有证据** | `evaluator.py:687-699`：`readiness = total_available_time / (horizon * n_total)`。 |
| 维修期间计入不可用时间 | **已实现且有证据** | `_finalize_availability` 按 failure record 的 `failure_time → fault_clear_time`（未修复则到 simulation_end）累计：`engine.py:2120-2149`；维修段位于该区间内。 |
| 检测期间如何处理 | **已实现（口径需确认）** | 检测耗时计入节点执行时间；若设备已故障，检测期间仍处于 unavailable 区间；若未故障，检测不产生不可用。当前配置检测为 0 时无额外占用。 |
| 子流程循环和时间推进是否反映到准备度 | **已实现且有证据** | 可用/不可用时间由 `failure_records` 决定，与循环无关；循环导致的任务时间只影响节点统计，不直接改变可用性。 |
| 结束可用性按仿真结束时刻状态 | **已实现且有证据** | `evaluator.py:663-672`：按 `currently_failed` 与 active repair 集合计算。 |
| 无故障、无维修，即使仍在贮存/值班/检测循环中，也计为可用 | **已实现且有证据** | `end_available_count = n_total - |end_failed ∪ end_repairing|`；未故障设备不因循环被排除。 |
| 正在维修时计为不可用 | **已实现且有证据** | `_repair_activity` 根据 `repair_started/repair_completed` 识别 active repair：`evaluator.py:379-400`；`end_repairing_ids` 参与不可用集合。 |
| unknown 状态是否影响结束可用性 | **已实现且有证据** | `unknown` 只用于流程结束状态分类（`_classify_end_state`：`evaluator.py:274-291`），不参与 `end_availability`；`tests/evaluation/test_evaluation_overall.py:330-380` 覆盖 unknown 与 repairing 并存。 |

### 2.8 Process/Reliability IR 与版本绑定

| 设计要求 | 状态 | 证据/说明 |
|---|---|---|
| Process IR 定义、校验、版本、hash | **已实现且有证据** | `process_ir.py:152-222`；`processes/store.py:88-177`；`versioning.py` 计算内容哈希。 |
| Reliability IR 定义、校验、绑定 Process 版本/hash | **已实现且有证据** | `reliability_ir.py:67-199`；`reliability_validation.py:132-373`；`reliability/store.py:95-150`。 |
| 实验读取绑定版本，不用最新版本替代 | **已实现且有证据** | `experiment_routes.py:70-73`、`simulation_routes.py:43-46`、`evaluation_routes.py:71-74`；`ProcessStore.get(process_id, version)`：`processes/store.py:169-177`；`ReliabilityStore.get(process_id, version, hash)`：`reliability/store.py:132-150`。 |
| 实验持久化保存 Process/Reliability 绑定 | **已实现且有证据** | `ExperimentRecord`：`experiments/store.py:44-60`；保存逻辑：`experiments/store.py:78-123`。 |
| 维修路径校验 | **存在实现偏差** | `readiness.py:292-306` 强制 `repair → test`，与“维修完成后直接返回任务，不再检测”冲突。 |

---

## 3. 后端实际运行流程

```text
POST /api/processes/{process_id}/experiments
        │
        ▼
ProcessStore.get(process_id, request.process_version)
        │  └─ 精确版本读取，不用 latest 替代
        ▼
ReliabilityStore.get(process_id, process.version, process.content_hash)
        │  └─ 精确绑定 Process 版本/hash 的 revision
        ▼
check_simulation_readiness(process, reliability, simulation_unit)
        │  ├─ 阶段 λ、检测 Ft、普通 task duration 检查
        │  └─ 阶段生命周期检查（当前强制维修后重新检测）
        ▼
SimulationConfig.model_validate(...)
        │  ├─ 时间窗口、单位、步长换算
        │  └─ step_effective = 1 day 换算到 simulation_unit
        ▼
simulate_and_evaluate(...)
        │
        ├─ run_simulation(...)
        │     │
        │     ├─ SimulationRuntime._validate()
        │     │     ├─ validate_process
        │     │     ├─ validate_reliability
        │     │     └─ λ 单位与 simulation_unit 匹配检查
        │     │
        │     ├─ _prepare_entities()
        │     │     └─ 每设备 reliability/business/detection 三个独立 RNG
        │     │
        │     ├─ 事件队列（heapq，按 time/order/kind/entity/node 排序）
        │     │     ├─ start
        │     │     ├─ node_entered
        │     │     ├─ task → complete_node at time+duration
        │     │     ├─ time_to_failure → failure_node at exact sampled time
        │     │     └─ partial exposure at simulation_end
        │     │
        │     ├─ 阶段任务完成
        │     │     ├─ _sample_stage_task():
        │     │     │     ├─ 当前已失效 → 跳过抽样
        │     │     │     ├─ 否则按 reliability_step 循环
        │     │     │     └─ 每步 U vs exp(-λ×累计暴露)（当前偏差点）
        │     │     ├─ 更新 stage_exposure
        │     │     └─ 进入检测
        │     │
        │     ├─ 检测节点完成
        │     │     ├─ currently_failed? → 以 Ft 抽样 detected
        │     │     ├─ 检测到故障 → repair_pending
        │     │     └─ 未检测到且曾维修 → 将“未检出”解释为修复成功
        │     │
        │     ├─ 阶段 decision
        │     │     ├─ detected → repair
        │     │     ├─ pass 且 total 未到 → stage_task
        │     │     └─ pass 且 total 已到 → end
        │     │
        │     ├─ 维修任务完成
        │     │     ├─ repair_count +1
        │     │     ├─ repair_completed
        │     │     ├─ stage_exposure=0
        │     │     └─ total 未到 → 重新检测（当前偏差点）
        │     │         total 已到 → 退出子流程
        │     │
        │     └─ 子流程出口 → 父流程；最终 simulation_end
        │
        └─ evaluate_simulation(...)
              ├─ overall_reliability = 1 - ever_failed/n
              ├─ end_availability = 1 - failed/repairing/n
              └─ readiness = total_available_time/(horizon×n)
        ▼
ExperimentStore.save(...)
        └─ 保存 Process/Reliability 绑定、配置、事件、抽样、评价
```

---

## 4. 关键代码证据

### 4.1 调用链与版本绑定

- 实验入口：`app/api/experiment_routes.py:62-189`
  - 读取精确 Process 版本：`process_store.get(process_id, request.process_version)`（第 70 行）
  - 读取绑定 Reliability：`reliability_store.get(process_id, process.version, process.content_hash)`（第 71-73 行）
  - 调用 `simulate_and_evaluate`（第 147 行）
  - 保存实验（第 181 行）
- 编排层：`app/analysis/service.py:23-42`，先 `run_simulation`，再 `evaluate_simulation`，再 `build_explanation`。
- ProcessStore 按版本读取：`app/processes/store.py:169-177`
- ReliabilityStore 按 process_version + process_hash 读取：`app/reliability/store.py:132-150`
- 实验持久化绑定：`app/experiments/store.py:44-60`、`78-123`

### 4.2 时间单位与每日步长

- 固定单位换算：`app/simulation/config.py:30-59`
- 默认 1 天步长：`app/simulation/config.py:101-128`
- 旧配置回退：`app/simulation/config.py:110-128`
- 测试：`tests/test_reliability_step_units.py:75-137`

### 4.3 阶段故障抽样公式（核心偏差）

实际代码：`app/simulation/engine.py:1501-1515`

```python
while visit_elapsed < duration - 1e-12:
    length = min(step, duration - visit_elapsed)
    visit_elapsed += length
    elapsed += length
    step_index += 1
    random_value = entity.reliability_rng.random()
    reliability = math.exp(-lam * elapsed)
    failed = random_value > reliability
```

设：

- 进入本任务前的累计暴露为 `E0`
- 步长为 `Δ`
- 第 k 步累计暴露为 `E_k = E0 + kΔ`
- 每步使用**独立**的 `U_k`

则第 k 步的失败概率为：

```text
P(fail at step k | 到达 step k) = 1 - exp(-λ × E_k)
```

整个 n 步都不失败的概率为：

```text
Π_{k=1..n} exp(-λ × E_k)
= exp(-λ × Σ E_k)
= exp(-λ × [n×E0 + Δ×n(n+1)/2])
```

当 `E0=0`、`Δ=1`、`T=30` 时，实际使用的生存概率是：

```text
exp(-λ × (1+2+...+30)) = exp(-λ × 465)
```

而标准指数模型应为：

```text
exp(-λ × T) = exp(-λ × 30)
```

以 λ=0.0015/day 为例：

```text
实际实现：exp(-0.0015 × 465) = 0.4978
标准指数：exp(-0.0015 × 30)  = 0.9560
```

这不是“边界差异”，而是数量级上的偏差。现有测试甚至把它固定为预期行为：

- `tests/test_stage_reliability_runtime.py:147-169`
  - 测试名：`test_stepwise_sampling_follows_image_formula_and_exposes_bias`
  - 断言：`stepwise_theory = 1 - exp(-lam * (30*31/2))`
  - 并断言 `empirical > standard_exponential + 0.2`

评价层也复用了这个偏置：

- `app/evaluation/evaluator.py:358-372`：`_stage_visit_survival` 返回 `exp(-λ × sum(cumulative_values))`
- `app/evaluation/evaluator.py:341-355`：`_stage_duration_survival` 也是按累计 step 求和

因此，不仅 Runtime 的故障抽样有偏，评价层输出的“理论可靠度”也同步偏离标准指数模型。

### 4.4 维修完成后的路径（核心偏差）

实际代码：`app/simulation/engine.py:364-374`

```python
lifecycle = self.stage_lifecycle_by_repair.get(node.id)
if lifecycle is not None:
    if lifecycle.total_duration is not None and (
        self._stage_total_reached(entity, lifecycle, time)
        or lifecycle.block_id in entity.stage_exit_after_repair
    ):
        ...
        return target, "total_duration_exit_after_repair"
    return lifecycle.test_node_id, "repair_task_completed_retest"
```

即：

- 子流程已到期 → 退出；
- 子流程未到期 → **返回 test_node_id，重新检测**，不是返回 stage_task。

启动前检查也强制这一语义：

- `app/simulation/readiness.py:292-306`
  - 检查 `_has_path(repair.id, test.id, subflow_edges)`；
  - 如果维修节点没有回到测试节点的路径，报错 `stage_repair_does_not_return_to_test`；
  - 错误信息明确写“维修后必须重新检测”。

测试也把该行为固定为预期：

- `tests/test_stage_lifecycle_semantics.py:232-261`
  - 断言存在 `stage_lifecycle_repair_task_completed_retest`
  - 断言 `fault_cleared` 发生
  - 断言设备最终进入 duty/transport 等后续节点

### 4.5 维修完成不清除故障状态

实际代码：`app/simulation/engine.py:1350-1393`

```python
record = self._open_failure_record(entity)
...
if record is not None:
    record.repair_count += 1
    record.repair_end_time = time
    if not entity.currently_failed and not record.repaired:
        record.repaired = True
        record.fault_clear_time = time
        ...
```

默认情况下，维修任务完成时 `entity.currently_failed` 仍为 true，因此：

- `record.repaired` 不会变成 true；
- `fault_clear_time` 不会设置；
- `repair_completed` 事件中 `repaired=false`、`currently_failed=true`。

只有两种情况会清除故障：

1. Process IR 在维修节点或后续节点显式执行 `set_state currently_failed=false`（`engine.py:1270-1272`）；
2. 后续检测节点未检出，且该故障已经历过维修：
   - `engine.py:1662-1684`
   - `record.repaired = True`
   - `entity.currently_failed = False`
   - 记录 `fault_cleared`，`source="post_repair_test_pass"`

这与“维修完成即恢复、直接返回任务”的规则不一致，也解释了为什么现有实验中会出现连续多次维修/复检。

### 4.6 检测通过/失败与阶段暴露

- 检测逻辑：`app/simulation/engine.py:1588-1715`
  - `had_fault = entity.currently_failed`
  - `detected = had_fault and random_value <= ft`
  - 检出 → `repair_pending = True`
  - 未检出且曾维修 → 视为 repair success，清除故障
  - 未检出且未维修 → 保留故障
- 阶段决策：`app/simulation/engine.py:343-363`
  - detected → repair
  - pass 且 total 未到 → stage_task
  - pass 且 total 已到 → end
- 暴露清零：`app/simulation/engine.py:1395-1411`
- 暴露累计：`app/simulation/engine.py:1493-1575`

### 4.7 总时长与退出

- 总时长判断：`app/simulation/engine.py:323-338`
- 阶段决策/维修后退出：`app/simulation/engine.py:343-375`
- 子流程退出：`app/simulation/engine.py:908-1024`
- 任务完成：`app/simulation/engine.py:799-820`、`1026-1181`

### 4.8 最终指标

- 总体可靠性：`app/evaluation/evaluator.py:621-622`
- 结束可用性：`app/evaluation/evaluator.py:663-672`
- 准备度：`app/evaluation/evaluator.py:687-699`
- 结束状态分类：`app/evaluation/evaluator.py:274-291`
- 维修活动识别：`app/evaluation/evaluator.py:379-400`

### 4.9 文档冲突

- `docs/simulation-runtime.md:123-137`
  - 明确写“阶段抽样仍保留 stepwise 算法：每步使用累计 R(t) 判断”，并承认改变步长会改变结果。
- `docs/simulation-runtime.md:201-216`
  - 明确写“维修任务完成后重新测试”“维修任务完成时清零该阶段暴露时间”。
- `docs/fault-lifecycle-technical-design.md:3`
  - 标注为 `design-only`，没有实现。
- `docs/fault-lifecycle-technical-design.md:143-156`
  - 设计的是区间抽样：`R(Δt)=exp(-λ×Δt)`、`failure = U >= R(Δt)`，与当前阶段 stepwise 累计 R(t) 不一致。

因此：

- 当前代码与 `docs/simulation-runtime.md` 基本一致；
- 但 `docs/simulation-runtime.md` 本身与本次任务中的“维修完成直接返回任务，不再检测”不一致；
- `docs/fault-lifecycle-technical-design.md` 与当前 Runtime 也不一致，且尚未落地。

---

## 5. 问题清单

### 5.1 影响仿真正确性的问题（最高优先级）

1. **阶段 stepwise 抽样公式错误（P0）**
   - 位置：`app/simulation/engine.py:1501-1515`
   - 现象：每步用新的 U 与累计 `exp(-λ×E_k)` 比较；
   - 后果：多步任务的生存概率变成 `Π exp(-λ×E_k)`，故障概率随任务时长呈近似平方级增长；
   - 证据：`tests/test_stage_reliability_runtime.py:147-169` 明确固定了该偏差；30 天、λ=0.0015 时实际生存约 0.4978，标准指数应为 0.9560。

2. **维修完成强制重新检测（P0）**
   - 位置：`app/simulation/engine.py:364-374`
   - 现象：未到期时返回 `lifecycle.test_node_id`；
   - 后果：每次维修后必须再抽一次检测；检测失败会继续维修，形成“维修—复检—维修”链，改变任务次数、维修次数、总时长消耗和可用性；
   - 校验层还强制该行为：`app/simulation/readiness.py:292-306`。

3. **维修完成默认不清除故障（P0）**
   - 位置：`app/simulation/engine.py:1350-1411`
   - 现象：`currently_failed` 保持 true，只有显式 effect 或后续“未检出”才清除；
   - 后果：`repair_completed` 不等于“修复完成”，设备可能长期保持故障状态，准备度/结束可用性被拉低；
   - 与“维修完成直接恢复”的规则冲突。

4. **故障状态机未落地（P1，架构级）**
   - `docs/fault-lifecycle-technical-design.md` 设计 `NORMAL → LATENT → DETECTED → REPAIRING → NORMAL`，但当前 Runtime 只有 `currently_failed` 布尔值和 `repair_pending`；
   - 未实现 LATENT/DETECTED/REPAIRING 的独立状态、检测前暂停抽样、部分区间语义等；
   - 这会影响“故障累计状态”和“检测/维修”语义的长期一致性。

### 5.2 影响指标准确性的问题

1. **理论可靠度指标同步继承抽样偏差（P1）**
   - `app/evaluation/evaluator.py:341-372` 使用累计 step 求和；
   - 输出会与标准指数模型 `exp(-λT)` 明显不同；
   - 当前实验中的“理论可靠度”不能解释为标准指数可靠度。

2. **准备度使用整个故障区间而非仅维修区间（P1，口径需确认）**
   - `app/simulation/engine.py:2120-2149`：`failure_time → fault_clear_time`（未修复到 simulation_end）；
   - 如果设计定义“只把维修时间计为不可用”，当前会把检测等待、潜伏故障时间也计入不可用；
   - 如果设计定义“故障确认后即不可用”，当前符合。需要业务确认后固定口径。

3. **重复维修链导致维修次数/不可用时间膨胀（P1）**
   - 由“维修后复检 + 维修完成不清故障”共同导致；
   - 评价层的 `repair_count`、`unavailable_time`、`readiness` 会反映这一链路，而不是设计预期的单次维修。

### 5.3 边界条件问题

1. **已失效设备执行阶段任务时跳过暴露抽样（P1/P2）**
   - `app/simulation/engine.py:1478-1489`
   - 任务仍执行，但不增加 `stage_exposure`；
   - 如果规则要求“所有任务时长都累计暴露”，这是偏差；如果规则允许“故障确认后暂停抽样”，则需在规则中明确。

2. **任务中故障时暴露在故障 step 截止（P1/P2）**
   - `app/simulation/engine.py:1539-1543`、`1575`
   - `stage_sampling.exposure_end` 是故障 step 的累计暴露，不是完整任务时长；
   - 设计文档中的区间模型则要求整个抽样区间都计入暴露；
   - 当前行为会使“暴露时间”小于“任务执行时间”。

3. **同一阶段块再次进入时的暴露初始化（P2，尚无法确认）**
   - `_exit_subflow` 不清空 `stage_exposure`；
   - 若同一块之后再次进入，是否会错误继承上次暴露，取决于业务是否允许重复进入同一子流程；当前流程未覆盖该场景，建议运行时验证。

4. **检测节点正时长与总时长截止的交互（P2，需运行时验证）**
   - 代码在检测完成后才检查 total_duration；
   - 若检测时长 > 剩余子流程时间，是否允许检测跨过截止并完成，当前静态代码是允许的；
   - 需要补充专门的运行时用例确认这是否符合设计。

5. **等号边界不一致（P3）**
   - 阶段抽样使用 `random_value > reliability`（`engine.py:1515`）；
   - interval_end 使用 `random_value >= probability`（`engine.py:1789`）；
   - 等于边界的行为不完全一致，建议统一。

### 5.4 测试覆盖不足

现有测试覆盖较好的部分：

- 总时长循环、到期退出、维修等待、零耗时检测：`tests/test_stage_total_duration.py`
- 阶段生命周期、检测通过/失败、复检路径：`tests/test_stage_lifecycle_semantics.py`
- 阶段抽样、检测率、RNG、复现性：`tests/test_stage_reliability_runtime.py`
- 年/月/天步长：`tests/test_reliability_step_units.py`
- 指标公式、结束可用性、unknown/repairing：`tests/evaluation/`
- 部分暴露、时间推进、故障路由：`tests/test_simulation_runtime.py`

但存在以下覆盖缺口或“测试固化了偏差”：

1. **没有“维修完成直接返回任务”的测试**；
   - 相反，`tests/test_stage_lifecycle_semantics.py:232-261` 断言维修后重新检测。
2. **没有标准指数阶段生存概率的测试**；
   - 相反，`tests/test_stage_reliability_runtime.py:147-169` 断言累计 R(t) 偏差。
3. **没有“维修完成即清除故障，不经过检测”的测试**。
4. **没有“已失效设备执行阶段任务时是否应累计暴露”的规则测试**。
5. **没有“检测正时长跨越子流程截止”的边界测试**。
6. **没有“同一阶段块重复进入时暴露是否重置”的测试**。
7. **没有 day/month/year 下阶段生存概率与解析 `exp(-λT)` 的对照测试**。

### 5.5 文档与实际实现不一致

1. `docs/simulation-runtime.md:123-137` 承认 stepwise 累计 R(t) 算法，并说明步长改变会影响结果；这与标准指数模型 `R(t)=exp(-λt)` 不一致。
2. `docs/simulation-runtime.md:201-216` 明确写“维修完成后重新测试”；与本次任务规则“维修完成直接返回任务，不再检测”冲突。
3. `docs/fault-lifecycle-technical-design.md:3` 明确为 design-only；其区间抽样、LATENT/DETECTED/REPAIRING 状态机未在当前 Runtime 实现。
4. `app/simulation/engine.py:2210-2290` 的 warning 也把 `stage_lifecycle_semantics` 和 `stage_condition_uses_legacy_attribute` 作为运行时覆盖 IR 的提示，说明 IR 与实际路由语义并不完全一致。
5. `engine.py:2277-2289` 的 `stage_pass_edge_runtime_override` warning 文案称运行时“直接退出阶段”，但在有 total_duration 且未到期时实际是返回 stage_task；该 warning 的口径需要核对。

---

## 6. 测试覆盖情况

### 6.1 已执行测试

本次只读执行了以下相关测试（未修改测试，未创建实验）：

- `tests/test_stage_lifecycle_semantics.py`
- `tests/test_stage_total_duration.py`
- `tests/test_stage_reliability_runtime.py`
- `tests/test_reliability_step_units.py`
- `tests/evaluation/`
- `tests/test_multi_group_reliability.py`
- `tests/test_equipment_support_flow.py`
- `tests/test_equipment_support_parent_repair.py`

结果：全部通过。

**重要说明**：测试通过只能说明“当前实现与当前测试预期一致”，不能说明“当前实现符合本次任务列出的最新规则”。其中部分测试恰恰固化了与最新规则不一致的语义：

- 维修后重新检测：`tests/test_stage_lifecycle_semantics.py:232-261`
- 阶段抽样累计 R(t) 偏差：`tests/test_stage_reliability_runtime.py:147-169`

### 6.2 覆盖矩阵

| 规则 | 覆盖情况 | 说明 |
|---|---|---|
| 总时长循环/退出 | **有覆盖** | `test_stage_total_duration.py:161-219` |
| 维修等待到期后退出 | **有覆盖** | `test_stage_total_duration.py:196-219` |
| 维修后暴露清零 | **有覆盖** | `test_stage_total_duration.py:173-193` |
| 检测零耗时 | **有覆盖** | `test_stage_total_duration.py:222-238` |
| 检测通过返回任务 | **有覆盖**（阶段有 total_duration） | `test_stage_total_duration.py:161-170` |
| 检测失败进入维修 | **有覆盖** | `test_stage_lifecycle_semantics.py` |
| 维修完成直接返回任务 | **无覆盖，且现有测试断言相反** | `test_stage_lifecycle_semantics.py:232-261` |
| 维修完成即清除故障 | **无覆盖，且现有实现默认不清除** | `engine.py:1350-1411` |
| 阶段标准指数生存 | **无覆盖，且现有测试断言偏差** | `test_stage_reliability_runtime.py:147-169` |
| 年/月/天每日判断 | **有覆盖（默认步长）** | `test_reliability_step_units.py:84-137` |
| 普通 task 每日判断 | **无覆盖/不适用** | 普通 task 使用任务级抽样，不是每日 stepwise |
| 已失效设备暴露策略 | **无覆盖** | `engine.py:1478-1489` |
| 正时长检测跨越截止 | **无覆盖** | 代码允许，需运行时验证 |
| 同一阶段块重复进入 | **无覆盖** | 当前流程未涉及 |
| 总体可靠性公式 | **有覆盖** | `test_evaluation_overall.py`、`test_stage_lifecycle_semantics.py:321-341` |
| 准备度公式 | **有覆盖** | 同上 |
| 结束可用性/unknown/repairing | **有覆盖** | `test_evaluation_overall.py:330-380` |
| 版本绑定 | **有覆盖** | `tests/test_experiments_api.py`、`test_simulation_runtime.py` |
| Process/Reliability IR 校验 | **有覆盖** | `test_validation.py`、`test_reliability_validation.py` |

---

## 7. 最终判断

### 7.1 当前后端是否已经具备完整运行机制？

**具备“可运行的完整链路”，但尚未具备“完全符合本次设计规则”的运行机制。**

- 事件队列、时间推进、子流程嵌套、总时长、检测、维修、暴露累计/重置、事件记录、指标评价、实验持久化、版本绑定都已实现。
- 但核心可靠性抽样和维修生命周期存在实质性偏差，不能仅凭“流程能跑通/实验能出结果”判定符合设计。

### 7.2 哪些核心规则已经实现？

- 贮存/值班子流程独立 `total_duration`；
- 总时长从进入子流程开始计算；
- 两个子流程独立计时；
- 内部任务时长与总时长独立；
- 总时长未到继续循环，到期退出；
- 到期时正在任务，先完成任务；
- 到期时正在维修，等待维修完成；
- 检测零耗时（默认配置）；
- 维修耗时推进时间；
- 暴露时间跨轮累计；
- 检测/维修期间暂停累计；
- 维修完成时暴露清零；
- 不同设备暴露状态独立；
- 总体可靠性、准备度、结束可用性的公式；
- Process/Reliability IR 版本绑定与实验持久化。

### 7.3 哪些核心规则未实现或存在偏差？

1. **阶段故障抽样不是标准指数模型**：实际为 `Π exp(-λ×E_k)`，应改为正确的区间/增量风险模型（例如每步使用 `exp(-λ×Δ)`，或一次抽样 time-to-failure）。
2. **维修完成后没有直接返回任务**：实际强制重新检测；`readiness.py` 还强制要求维修后回到测试。
3. **维修完成默认不清除故障**：`currently_failed` 仍为 true，只有显式 effect 或后续未检出才清除。
4. **故障状态机未落地**：没有 LATENT/DETECTED/REPAIRING 的独立状态，`currently_failed` 混合了多种语义。
5. **普通 task 的每日判断**：当前 `time_to_failure` 是每个任务一次抽样，`interval_end` 是任务结束抽样；只有阶段任务按 stepwise 每日抽样。
6. **已失效设备的暴露策略、故障 step 截止、同块重复进入、正时长检测跨截止**等边界口径尚未确认。

### 7.4 当前实验结果是否能够代表预期仿真机制？

**不能完全代表。**

主要影响：

- 阶段故障概率被严重高估，导致可靠性偏低、故障次数偏多；
- 维修后复检 + 维修不清故障，导致维修次数、不可用时间偏多，准备度偏低；
- 评价层的理论可靠度复用了同一偏差，结果不能解释为标准指数可靠度；
- 结束可用性公式本身正确，但其输入状态受上述偏差影响。

因此，当前历史实验结果可以用于“验证当前实现的行为”，但**不能直接作为本次最新设计规则下的可靠性结论**。

### 7.5 如果要达到目标，最优先需要解决的后端问题

1. **修正阶段故障抽样公式（最高优先级）**
   - 目标：阶段任务生存概率应为标准指数 `exp(-λT)`（或按设计明确的增量风险模型）；
   - 受影响：`engine.py:_sample_stage_task`、`evaluator.py:_stage_visit_survival`、`_stage_duration_survival`；
   - 需要同步更新测试，删除 `test_stepwise_sampling_follows_image_formula_and_exposes_bias` 中固化偏差的断言。

2. **修正维修生命周期**
   - 维修完成应清除故障/恢复可用状态；
   - 维修完成应直接返回当前阶段任务，不再经过检测；
   - 移除 `readiness.py` 中“维修必须回到测试节点”的强制校验；
   - 更新 `test_stage_lifecycle_semantics.py` 中“维修后重新检测”的断言。

3. **统一故障状态模型**
   - 明确 `currently_failed` 与 LATENT/DETECTED/REPAIRING 的关系；
   - 明确“故障确认后是否暂停暴露”“维修完成是否立即恢复”等状态转移；
   - 这将决定准备度和结束可用性的口径。

4. **补充边界测试**
   - 维修完成直接返回任务；
   - 维修完成清除故障；
   - 阶段标准指数生存概率；
   - 已失效设备暴露策略；
   - 正时长检测跨截止；
   - 同阶段块重复进入；
   - day/month/year 下的解析对照。

5. **对齐文档与 IR 语义**
   - 明确哪一份文档是权威设计；
   - 统一 `docs/simulation-runtime.md`、`docs/fault-lifecycle-technical-design.md` 与实际代码；
   - 处理 Runtime 对 Process IR 阶段路由的覆盖 warning，避免“IR 写一种、运行另一种”。

---

## 8. 审查结论摘要

- **架构链路：完整。**
- **基础运行机制：可用。**
- **总时长/嵌套循环/暴露重置/三个指标：主体已实现。**
- **阶段可靠性抽样：存在实质性公式偏差。**
- **维修生命周期：与最新规则明显不符（强制复检、默认不清故障）。**
- **当前实验结果：不能直接代表最新设计规则下的预期机制。**

> 建议将本报告中的“P0”问题作为后续修复的准入门槛；在修正阶段抽样与维修生命周期之前，不建议用现有实验结论做可靠性/准备度的最终决策。
