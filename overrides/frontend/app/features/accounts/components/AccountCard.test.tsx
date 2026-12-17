// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { AccountCard, type AccountCardProps } from './AccountCard';

// props 只使用离线测试账号，备注和服务端兼容显示名故意相同。
const props: AccountCardProps = {
  account: { id: '123456', nickname: '主号', remark: '主号', platform_nickname: '晴空小店', enabled: true, auto_confirm: false, auto_consign: false, auto_bargain: false },
  refreshing: false, deleting: false, onRefreshProfile: vi.fn(), onReauthorize: vi.fn(),
  onVerify: vi.fn(), onEdit: vi.fn(), onAI: vi.fn(), onTasks: vi.fn(), onToggle: vi.fn(), onDelete: vi.fn(),
};
afterEach(cleanup);

test('保留备注标题，ID 上方独立展示闲鱼昵称', /* 核对标题和副标题的数据来源。 */ () => {
  render(<AccountCard {...props} />);
  expect(screen.getByRole('heading').textContent).toBe('主号');
  expect(screen.getAllByText('主号')).toHaveLength(1);
  expect(screen.getByText('ID: 123456').previousElementSibling?.textContent).toBe('晴空小店');
});

test('昵称未同步时不冒用备注或登录名，未设备注时只展示一次昵称', /* 覆盖空值与刷新。 */ () => {
  const { rerender } = render(<AccountCard {...props} account={{ ...props.account, username: 'loginOnly', platform_nickname: '' }} />);
  expect(screen.queryByText('loginOnly')).toBeNull();
  expect(screen.getByText('闲鱼昵称未同步')).toBeTruthy();
  rerender(<AccountCard {...props} account={{ ...props.account, remark: '' }} />);
  expect(screen.getByRole('heading').textContent).toBe('晴空小店');
  expect(screen.getAllByText('晴空小店')).toHaveLength(1);
});
