import { tableFeatures, useTable } from '@tanstack/react-table'
import type { ColumnDef, RowData } from '@tanstack/react-table'
import type { ReactNode } from 'react'

/**
 * Shared table features (module scope — useTable requires stable inputs).
 * Pages build columns with createColumnHelper<typeof TABLE_FEATURES, T>().
 */
export const TABLE_FEATURES = tableFeatures({})

/**
 * Thin TanStack Table v9 wrapper: server-side data (no client sorting or
 * paging — the API owns filtering/sorting/pagination per design D10).
 */
export function DataTable<T extends RowData>({
  columns,
  data,
  empty,
}: {
  columns: ColumnDef<typeof TABLE_FEATURES, T>[]
  data: T[]
  empty?: ReactNode
}) {
  const table = useTable({ features: TABLE_FEATURES, columns, data })

  if (data.length === 0 && empty) {
    return <>{empty}</>
  }

  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full text-sm">
        <thead className="bg-muted/50">
          {table.getHeaderGroups().map((headerGroup) => (
            <tr key={headerGroup.id}>
              {headerGroup.headers.map((header) => (
                <th key={header.id} className="px-4 py-2 text-left font-medium whitespace-nowrap">
                  {header.isPlaceholder ? null : <table.FlexRender header={header} />}
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map((row) => (
            <tr key={row.id} className="border-t">
              {row.getAllCells().map((cell) => (
                <td key={cell.id} className="px-4 py-2 align-middle">
                  <table.FlexRender cell={cell} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}