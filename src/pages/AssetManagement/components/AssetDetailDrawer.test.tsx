import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Asset } from '../types';
import { AssetDetailDrawer } from './AssetDetailDrawer';

vi.mock('../../../components/AssetReadonlyDetail', () => ({
  AssetReadonlyDetailInner: () => <div>Asset details content</div>,
}));

const drawerAsset = { id: 'asset-1', hostname: 'edge-01', asset_tag: 'NET-001' } as Asset;

const renderDrawer = (onClose = vi.fn()) => {
  render(
    <>
      <button type="button">Background action</button>
      <AssetDetailDrawer isOpen onClose={onClose} drawerAsset={drawerAsset} language="en" />
    </>,
  );
  return onClose;
};

afterEach(cleanup);

describe('AssetDetailDrawer', () => {
  it('closes when the user presses outside the drawer', () => {
    const onClose = renderDrawer();

    fireEvent.pointerDown(screen.getByRole('button', { name: 'Background action' }));

    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('stays open when the user presses inside the drawer', () => {
    const onClose = renderDrawer();

    fireEvent.pointerDown(screen.getByText('Asset details content'));

    expect(onClose).not.toHaveBeenCalled();
  });

  it('keeps the close button and Escape behavior', () => {
    const onClose = renderDrawer();

    fireEvent.click(screen.getByRole('button', { name: 'Close asset details' }));
    expect(onClose).toHaveBeenCalledTimes(1);

    onClose.mockClear();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
