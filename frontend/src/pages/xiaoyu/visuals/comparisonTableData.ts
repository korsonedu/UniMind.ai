interface ComparisonTableRow {
  dimension: string;
  cells: string[];
  pitfall: string;
}

const dimensionHeaders = new Set([
  '对比维度', '比较维度', '维度', '对比项目', '比较项目', 'dimension', 'comparison dimension',
]);
const legacyDimensionHeaders = new Set([
  'criterion', 'criteria', 'test', 'species', "student's step", 'student’s step',
]);

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function text(value: unknown): string {
  if (typeof value === 'string') return value;
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
}

function positionalCells(row: Record<string, unknown>): unknown[] | undefined {
  if (Array.isArray(row.cells)) return row.cells;
  if (Array.isArray(row.values)) return row.values;
  return undefined;
}

export function normalizeComparisonTable(payload: unknown) {
  const table = asRecord(payload);
  if (!table || !Array.isArray(table.rows) || !table.rows.length) return null;

  const rawHeaders = Array.isArray(table.columns) && table.columns.length ? table.columns : table.headers;
  if (!Array.isArray(rawHeaders) || !rawHeaders.length) return null;
  const headers = rawHeaders.map(text);
  if (headers.some(header => !header.trim())) return null;

  const [firstHeader] = headers;
  const firstHeaderKey = firstHeader.trim().toLowerCase();
  // Broad legacy aliases like "Species" can also name a real data column.
  const hasDimensionHeader = dimensionHeaders.has(firstHeaderKey) || (
    legacyDimensionHeaders.has(firstHeaderKey) && table.rows.every(rawRow => {
      if (Array.isArray(rawRow)) return rawRow.length === headers.length;
      const row = asRecord(rawRow);
      if (!row) return false;
      const cells = positionalCells(row);
      if (cells) return cells.length === headers.length - 1;
      return !row.dimension && !row.label && Object.hasOwn(row, firstHeader);
    })
  );
  const columns = hasDimensionHeader ? headers.slice(1) : headers;
  if (!columns.length) return null;

  const rows: ComparisonTableRow[] = [];
  for (const rawRow of table.rows) {
    let dimension: string;
    let values: unknown[];
    let pitfall = '';
    if (Array.isArray(rawRow)) {
      const [label, ...cells] = rawRow;
      dimension = text(label).trim();
      values = cells;
    } else {
      const row = asRecord(rawRow);
      if (!row) return null;
      dimension = text(row.dimension).trim() || text(row.label).trim()
        || (hasDimensionHeader ? text(row[firstHeader] ?? row[firstHeader.trim()]).trim() : '');
      values = positionalCells(row) ?? columns.map(column => row[column] ?? row[column.trim()]);
      // The old micro-lesson sanitizer padded canonical rows to the width of all headers.
      if (hasDimensionHeader && values === row.cells && values.length === headers.length && values.at(-1) === '—') {
        values = values.slice(0, -1);
      }
      pitfall = text(row.pitfall).trim();
    }
    if (!dimension || values.length !== columns.length) return null;
    rows.push({
      dimension,
      cells: values.map(value => {
        const cell = text(value);
        const trimmed = cell.trim();
        return !trimmed || trimmed === '—' ? '—' : cell;
      }),
      pitfall,
    });
  }
  if (!rows.some(row => row.cells.some(cell => cell !== '—'))) return null;

  return {
    title: text(table.title).trim(),
    subtitle: text(table.subtitle).trim(),
    dimensionHeader: hasDimensionHeader ? firstHeader.trim() : '对比维度',
    columns: columns.map(column => column.trim()),
    rows,
  };
}
