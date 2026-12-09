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
