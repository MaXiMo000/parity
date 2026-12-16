import type { Node } from '../api'

/** DetailPanel's "what is this node" header line, factored out so it's
 * testable without a DOM. node.kind decides which of the REST/GraphQL
 * fields are set; the other side is always null. */
export function nodeLabel(node: Node): { eyebrow: string; title: string } {
  if (node.kind === 'graphql_field') {
    return { eyebrow: `${node.type_name} field`, title: node.field_name ?? '' }
  }
  return { eyebrow: `${node.method} · ${node.path_template}`, title: node.operation_id ?? '' }
}
