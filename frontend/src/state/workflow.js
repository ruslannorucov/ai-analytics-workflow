// The workflow's structure, as GET /workflow describes it, in the order the UI shows it.

/** Workflow nodes in order, each followed by its human checkpoint (if it has one). */
export function workflowSteps(workflow) {
  if (!workflow) return [];
  const steps = [];
  for (const node of orderedNodes(workflow)) {
    steps.push({ id: node.id, label: node.label, description: node.description });
    if (node.checkpoint) steps.push({ ...node.checkpoint, checkpointOf: node.id });
  }
  return steps;
}

/** Nodes in the order the edges visit them, starting at the entry node. */
export function orderedNodes(workflow) {
  const byId = new Map(workflow.nodes.map((n) => [n.id, n]));
  const order = [];
  let current = workflow.entry_node;
  while (current && byId.has(current) && !order.includes(byId.get(current))) {
    order.push(byId.get(current));
    current = workflow.edges.find((e) => e.source === current)?.target;
  }
  for (const node of workflow.nodes) if (!order.includes(node)) order.push(node);
  return order;
}

/** Uploaded files are datasets with ids file_... (POST /uploads). */
export const isFileDataset = (datasetId) => typeof datasetId === 'string' && datasetId.startsWith('file_');

/**
 * The workflow as one run sees it: nodes for another kind of dataset are left out
 * (only_for), with their edges, and the picture starts at the first start node left.
 * A database run shows no Excel Agent; a run about an uploaded file starts with it.
 */
export function workflowFor(workflow, datasetId) {
  if (!workflow) return workflow;
  const kind = isFileDataset(datasetId) ? 'file' : 'database';
  const nodes = workflow.nodes.filter((n) => !n.only_for || n.only_for === kind);
  if (nodes.length === workflow.nodes.length) return workflow;
  const ids = new Set(nodes.map((n) => n.id));
  const starts = (workflow.start_nodes ?? []).filter((id) => ids.has(id));
  return {
    ...workflow,
    nodes,
    edges: workflow.edges.filter((e) => ids.has(e.source) && ids.has(e.target)),
    start_nodes: starts,
    entry_node: ids.has(workflow.entry_node) ? workflow.entry_node : (starts[0] ?? nodes[0]?.id),
  };
}
