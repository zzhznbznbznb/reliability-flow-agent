export const TASK_TIME_KIND = {
  test: "test",
  repair: "repair",
  stageActivity: "stage_activity",
  ordinaryTask: "ordinary_task",
};

const STAGE_NAME_TERMS = ["贮存", "值班"];
const STAGE_ID_TERMS = ["storage", "duty"];
const DURATION_REQUIRED_KINDS = new Set([
  TASK_TIME_KIND.repair,
  TASK_TIME_KIND.stageActivity,
]);

export function moduleType(config) {
  return config?.module_type || "activity";
}

export function isTestNodeName(name) {
  const text = String(name || "").replace(/[（(][^）)]*[）)]/g, "").replace(/测试场|检测场/g, "").trim();
  return ["测试", "检测", "检验", "检查", "试验", "巡检", "自检", "复检", "点检"].some((term) => text.includes(term));
}

export function isRepairNode(node) {
  if (node?.type !== "task") return false;
  const text = `${node.id || ""} ${node.name || ""}`.toLowerCase();
  return text.includes("repair") || text.includes("维修");
}

export function isStageSubprocessName(node) {
  if (!node) return false;
  const name = String(node.name || "");
  const nodeId = String(node.id || "").toLowerCase();
  return (
    STAGE_NAME_TERMS.some((term) => name.includes(term)) ||
    STAGE_ID_TERMS.some((term) => nodeId.includes(term))
  );
}

export function isStageSubprocess(node, config) {
  if (node?.type !== "subprocess") return false;
  return moduleType(config) === "stage" || isStageSubprocessName(node);
}

export function isTestNode(node, config) {
  if (node?.type !== "task") return false;
  return moduleType(config) === "test" || isTestNodeName(node.name);
}

function configMapFromReliability(reliability) {
  const map = new Map();
  for (const config of reliability?.nodes || []) {
    map.set(config.node_id, config);
  }
  return map;
}

export function buildTimeSemantics(spec, reliability) {
  const configs = configMapFromReliability(reliability);
  const kinds = new Map();
  const stageSubprocessIds = new Set();
  const stageAncestors = new Map();

  const visit = (nodes, stageAncestor) => {
    for (const node of nodes || []) {
      if (node.type === "subprocess") {
        const stage = isStageSubprocess(node, configs.get(node.id));
        if (stage) stageSubprocessIds.add(node.id);
        visit(
          node.subflow?.nodes,
          stage ? node.id : stageAncestor,
        );
        continue;
      }
      if (node.type !== "task") continue;
      let kind;
      if (isTestNode(node, configs.get(node.id))) {
        kind = TASK_TIME_KIND.test;
      } else if (isRepairNode(node)) {
        kind = TASK_TIME_KIND.repair;
      } else if (stageAncestor) {
        kind = TASK_TIME_KIND.stageActivity;
      } else {
        kind = TASK_TIME_KIND.ordinaryTask;
      }
      kinds.set(node.id, kind);
      stageAncestors.set(node.id, stageAncestor || null);
    }
  };

  visit(spec?.nodes, null);

  return {
    kinds,
    stageSubprocessIds,
    kindFor: (nodeId) => kinds.get(nodeId) || null,
    isTest: (nodeId) => kinds.get(nodeId) === TASK_TIME_KIND.test,
    isRepair: (nodeId) => kinds.get(nodeId) === TASK_TIME_KIND.repair,
    isStageActivity: (nodeId) =>
      kinds.get(nodeId) === TASK_TIME_KIND.stageActivity,
    isOrdinaryTask: (nodeId) =>
      kinds.get(nodeId) === TASK_TIME_KIND.ordinaryTask,
    isStageSubprocess: (nodeId) => stageSubprocessIds.has(nodeId),
    stageAncestor: (nodeId) => stageAncestors.get(nodeId) || null,
    requiresDuration: (nodeId) =>
      DURATION_REQUIRED_KINDS.has(kinds.get(nodeId)),
  };
}

function finiteDuration(value) {
  const duration = Number(value);
  return Number.isFinite(duration) && duration > 0 ? duration : 0;
}

/**
 * Computes the simulation window from durations configured on the Process IR.
 * Stage subprocesses use their declared subflow.total_duration; other scopes
 * follow the longest reachable route and add task/subprocess durations.
 */
export function configuredProcessDuration(spec, reliability) {
  const semantics = buildTimeSemantics(spec, reliability);

  const scopeDuration = (scope) => {
    const nodes = Array.isArray(scope?.nodes) ? scope.nodes : [];
    const nodeById = new Map(nodes.map((node) => [node.id, node]));
    const outgoing = new Map(nodes.map((node) => [node.id, []]));
    for (const edge of scope?.edges || []) {
      const from = edge.from ?? edge.source;
      const to = edge.to ?? edge.target;
      if (!outgoing.has(from) || !nodeById.has(to)) continue;
      outgoing.get(from).push(to);
    }

    const weight = (node) => {
      if (!node) return 0;
      if (node.type === "task") {
        return semantics.isTest(node.id) ? 0 : finiteDuration(node.duration);
      }
      if (node.type !== "subprocess") return 0;
      if (semantics.isStageSubprocess(node.id)) {
        const declared = finiteDuration(node.subflow?.total_duration);
        if (declared > 0) return declared;
      }
      return scopeDuration(node.subflow);
    };

    const memo = new Map();
    const visiting = new Set();
    const routeDuration = (nodeId) => {
      if (memo.has(nodeId)) return memo.get(nodeId);
      if (visiting.has(nodeId)) return 0;
      const node = nodeById.get(nodeId);
      if (!node) return 0;
      visiting.add(nodeId);
      const next = outgoing.get(nodeId) || [];
      const continuation = next.length
        ? Math.max(...next.map(routeDuration))
        : 0;
      visiting.delete(nodeId);
      const total = weight(node) + continuation;
      memo.set(nodeId, total);
      return total;
    };

    const starts = scope?.start_node_id && nodeById.has(scope.start_node_id)
      ? [scope.start_node_id]
      : nodes.filter((node) => node.type === "start").map((node) => node.id);
    return starts.length ? Math.max(...starts.map(routeDuration)) : 0;
  };

  return scopeDuration(spec);
}
