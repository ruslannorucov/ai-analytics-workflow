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
