/** Internal table IDs have no dots. The entire suffix is the column or field path. */
export function internalColumn(ref: string): { table: string; column: string } | undefined {
  const match = /^(table_[0-9a-f]{32})\.(.*)$/.exec(ref);
  return match ? { table: match[1], column: match[2] } : undefined;
}
