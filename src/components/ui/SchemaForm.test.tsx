// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { SchemaForm, validateSchemaForm, type FieldSpec } from './SchemaForm';

afterEach(cleanup);

interface DemoModel extends Record<string, unknown> { name: string; port: number | ''; enabled: boolean; mode: string; secret: string; configJson: string; tags: string[];}

const fields: FieldSpec<DemoModel>[] = [
  { name: 'name', label: { zh: '名称', en: 'Name' }, type: 'text', required: true, minLength: 2 },
  { name: 'port', label: 'Port', type: 'number', min: 1, max: 65535 },
  { name: 'enabled', label: 'Enabled', type: 'switch' },
  {name: 'mode', label: 'Mode', type: 'select', options: [ { value: 'ssh', label: 'SSH' }, { value: 'snmp', label: 'SNMP' }, ],},
  {name: 'secret', label: 'Secret', type: 'password', visibleWhen: (v) => v.mode === 'ssh',},
  { name: 'configJson', label: 'Config JSON', type: 'json' },
  {name: 'tags', label: 'Tags', type: 'multiselect', options: [ { value: 'core', label: 'Core' }, { value: 'edge', label: 'Edge' }, ],},
];

describe('SchemaForm & validateSchemaForm', () => {
  it('validates required, numeric bounds, minLength, and JSON syntax', () => {
    const errors = validateSchemaForm(fields, { name: '', port: 70000, enabled: true, mode: 'snmp', secret: '', configJson: '{bad json', tags: [], }, 'en');
    expect(errors.name).toContain('required');
    expect(errors.port).toContain('65535');
    expect(errors.configJson).toContain('valid JSON');
    expect(errors.secret).toBeUndefined();
  });
  it('respects visibleWhen and updates values via onChange', () => {
    const onChange = vi.fn();
    const initial: DemoModel = { name: 'sw-01', port: 22, enabled: false, mode: 'snmp', secret: '', configJson: '{}', tags: [], };
    const { rerender } = render( <SchemaForm fields={fields} values={initial} onChange={onChange} language="en" />, );
    expect(screen.queryByLabelText('Secret')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Core' }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ tags: ['core'] }));
    rerender( <SchemaForm fields={fields} values={{ ...initial, mode: 'ssh' }} onChange={onChange} language="en" />,);
    expect(screen.getByLabelText('Secret')).toBeTruthy();
  });
});

