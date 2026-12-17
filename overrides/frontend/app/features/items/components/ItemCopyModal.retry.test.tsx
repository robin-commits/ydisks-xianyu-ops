// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { AccountDetail } from '../api';
import { ItemCopyModal } from './ItemCopyModal';

const api = vi.hoisted(() => ({
  previewItemCopy: vi.fn(), getItemPublishBatch: vi.fn(), startItemPublishBatch: vi.fn(),
  getShippingRules: vi.fn(), refreshPublishingAccount: vi.fn(), retryFailedItemPublishBatch: vi.fn(),
}));
vi.mock('../api', () => api);

const row = {
  id: 9, title: '资料', price: '3.60', quantity: 1, cookie_id: '2', item_id: '', status: 'failed',
  failure_kind: 'publish', error_message: '准备发布商品失败: 解析图片上传响应失败: invalid character (body=<!DOCTYPE html><html>private)',
};
const batch = { id: 'batch_copy_demo', status: 'failed', retryable: 1, updated_at: 'T1', rows: [row] };
const preview = { batch, rule_name: '发货', rule_enabled: true };
const completed = { ...batch, status: 'completed', retryable: 0, rows: [{ ...row, status: 'success', item_id: '200', error_message: '' }] };

function openPreview() {
  const view = render(<ItemCopyModal item={{ id: 1, cookie_id: '1', item_id: '100', item_title: '商品' }}
    accounts={[{ id: '2', enabled: true, cookie_configured: true } as AccountDetail]} accountName={id => id}
    onClose={vi.fn()} onPublished={vi.fn()} />);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: '预览同步' }));
  return view;
}
const retryButton = () => screen.findByRole('button', { name: '确认重试发布' });

beforeEach(() => {
  vi.resetAllMocks();
  api.previewItemCopy.mockResolvedValue(preview);
  api.getItemPublishBatch.mockResolvedValueOnce(batch).mockResolvedValue(completed);
  api.getShippingRules.mockResolvedValue([{ id: 7, cookie_id: '2', item_id: '200', trigger_type: 'order_paid', name: '发货', enabled: true }]);
});
afterEach(cleanup);

test('预览旧失败只给出提示，确认后核对账号、重试原批次并回读规则', async () => {
  openPreview();
  const retry = await retryButton();
  expect(document.body.textContent).not.toContain('private');
  expect(api.refreshPublishingAccount).not.toHaveBeenCalled();
  expect(api.retryFailedItemPublishBatch).not.toHaveBeenCalled();
  fireEvent.click(retry);
  fireEvent.click(retry);
  await screen.findByText(/已核对规则 #7/);
  expect(api.refreshPublishingAccount).toHaveBeenCalledWith('2', expect.objectContaining({ signal: expect.anything() }));
  expect(api.retryFailedItemPublishBatch).toHaveBeenCalledTimes(1);
  expect(api.retryFailedItemPublishBatch).toHaveBeenCalledWith(batch.id);
  expect(api.startItemPublishBatch).not.toHaveBeenCalled();
  expect(screen.queryByText('确认重试发布')).toBeNull();
});

test.each([
  { ...batch, retryable: 0 },
  { ...batch, rows: [{ ...row, failure_kind: 'uncertain_remote' }] },
  { ...batch, rows: [{ ...row, item_id: '200' }] },
  { ...batch, rows: [{ ...row, cookie_id: '3' }] },
  { ...batch, rows: [{ ...row, error_message: '平台结果未知' }] },
  { ...batch, rows: [row, row] },
])('不可确认的失败不允许再次提交', async current => {
  api.previewItemCopy.mockResolvedValue({ ...preview, batch: current });
  openPreview();
  await screen.findByText('失败');
  expect(screen.queryByText('确认重试发布')).toBeNull();
  expect(api.retryFailedItemPublishBatch).not.toHaveBeenCalled();
});

test('提交前批次发生变化时停止', async () => {
  api.getItemPublishBatch.mockReset().mockResolvedValue({ ...batch, rows: [{ ...row, price: '5' }] });
  openPreview();
  fireEvent.click(await retryButton());
  await screen.findByText(/原任务已变化/);
  expect(api.refreshPublishingAccount).not.toHaveBeenCalled();
  expect(api.retryFailedItemPublishBatch).not.toHaveBeenCalled();
});

test('目标账号无法确认时停止', async () => {
  api.refreshPublishingAccount.mockRejectedValue(new Error('请重新扫码'));
  openPreview();
  fireEvent.click(await retryButton());
  await screen.findByText('请重新扫码');
  expect(api.retryFailedItemPublishBatch).not.toHaveBeenCalled();
});

test('关闭弹窗中断重试前的账号检查', async () => {
  let done!: () => void;
  const wait = new Promise<void>(resolve => { done = resolve; });
  api.refreshPublishingAccount.mockReturnValue(wait);
  const view = openPreview();
  fireEvent.click(await retryButton());
  await waitFor(() => expect(api.refreshPublishingAccount).toHaveBeenCalled());
  view.unmount();
  done();
  await wait;
  expect(api.retryFailedItemPublishBatch).not.toHaveBeenCalled();
});

test('提交超时后仅回读一次，仍为旧快照时阻止重放', async () => {
  api.retryFailedItemPublishBatch.mockRejectedValue(new Error('超时'));
  api.getItemPublishBatch.mockReset().mockResolvedValue(batch);
  openPreview();
  fireEvent.click(await retryButton());
  await screen.findByText(/提交结果暂未确认/);
  expect(api.retryFailedItemPublishBatch).toHaveBeenCalledTimes(1);
  expect(api.getItemPublishBatch).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('确认重试发布')).toBeNull();
});
