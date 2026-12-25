import { describe, expect, it } from 'vitest';
import {
  buildImportPayloadRows,
  cellValueToCleanString,
  parseSpreadsheetMatrix,
} from './ipAddressImport';

describe('ipAddressImport', () => {
  it('cleans numeric cells without trailing .0 and keeps text leading zeros', () => {
    expect(cellValueToCleanString(99)).toBe('99');
    expect(cellValueToCleanString(809.0)).toBe('809');
    expect(cellValueToCleanString(12.5)).toBe('12.5');
    expect(cellValueToCleanString('009')).toBe('009');
    expect(cellValueToCleanString(' 文煜 ')).toBe('文煜');
    expect(cellValueToCleanString(null)).toBe('');
  });

  it('detects the screenshot layout without IP column and skips blank row 2', () => {
    const parsed = parseSpreadsheetMatrix([
      ['座位号', '部门', '姓名'],
      ['', '', ''],
      [99, 809, '文煜'],
    ]);
    expect(parsed.headerRowNumber).toBe(1);
    expect(parsed.mapping.address).toBeNull();
    expect(parsed.mapping.info_point).toBe(0);
    expect(parsed.mapping.department).toBe(1);
    expect(parsed.mapping.owner).toBe(2);
    expect(parsed.dataRows).toEqual([{ rowNumber: 3, cells: ['99', '809', '文煜'] }]);
    expect(buildImportPayloadRows(parsed.dataRows, parsed.mapping)).toEqual({ rows: [] });
  });

  it('skips title rows, auto-maps aliases, preserves row numbers, and enforces row cap', () => {
    const parsed = parseSpreadsheetMatrix([
      ['2026年办公区台账'],
      ['IP地址', '座位号', '部门', '姓名', '交换机端口', '备注'],
      ['', '', '', '', '', ''],
      ['10.88.1.99', 99, 809, '文煜', 'GigabitEthernet0/0/1', '主工位'],
      ['', '', '', '', '', ''],
    ]);
    expect(parsed.headerRowNumber).toBe(2);
    expect(parsed.mapping.address).toBe(0);
    expect(parsed.mapping.info_point).toBe(1);
    expect(parsed.mapping.department).toBe(2);
    expect(parsed.mapping.owner).toBe(3);
    expect(parsed.mapping.interface_name).toBe(4);
    expect(parsed.mapping.description).toBe(5);

    const built = buildImportPayloadRows(parsed.dataRows, parsed.mapping);
    expect(built.error).toBeUndefined();
    expect(built.rows).toEqual([
      {
        row_number: 4,
        address: '10.88.1.99',
        info_point: '99',
        department: '809',
        owner: '文煜',
        interface_name: 'GigabitEthernet0/0/1',
        description: '主工位',
      },
    ]);

    const capped = buildImportPayloadRows(
      [
        { rowNumber: 2, cells: ['10.0.0.1'] },
        { rowNumber: 3, cells: ['10.0.0.2'] },
      ],
      { ...parsed.mapping, info_point: null, department: null, owner: null, interface_name: null, description: null },
      1,
    );
    expect(capped.rows).toEqual([]);
    expect(capped.error).toContain('1');
  });
});
