export const FLOW_MODE_NEW = "new";
export const FLOW_MODE_EDIT = "edit";

export function createBlankProcessDraft(name = "未命名流程") {
  return {
    schema_version: "process-ir/1.0",
    name,
    description: "",
    status_catalog: [],
    start_node_id: "",
    end_node_ids: [],
    nodes: [],
    edges: [],
    guards: { max_node_visits: 10000 },
  };
}
