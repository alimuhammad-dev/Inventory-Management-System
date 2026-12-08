import type { CategoryTreeNode } from '@/types/api'

/** Flattened tree entry for parent selects and indented lists. */
export interface FlatCategory {
  node: CategoryTreeNode
  depth: number
}

export function flattenTree(nodes: CategoryTreeNode[], depth = 0): FlatCategory[] {
  const flat: FlatCategory[] = []
  for (const node of nodes) {
    flat.push({ node, depth })
    flat.push(...flattenTree(node.children, depth + 1))
  }
  return flat
}

/** All descendant ids of a node (excluding the node itself) — cycle-safe parent selection. */
export function collectDescendantIds(node: CategoryTreeNode): Set<string> {
  const ids = new Set<string>()
  const walk = (current: CategoryTreeNode): void => {
    for (const child of current.children) {
      ids.add(child.id)
      walk(child)
    }
  }
  walk(node)
  return ids
}

/** Build a full id → name map from a tree (for category name lookups). */
export function categoryNameMap(nodes: CategoryTreeNode[]): Map<string, string> {
  const map = new Map<string, string>()
  const walk = (current: CategoryTreeNode): void => {
    map.set(current.id, current.name)
    current.children.forEach(walk)
  }
  nodes.forEach(walk)
  return map
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}