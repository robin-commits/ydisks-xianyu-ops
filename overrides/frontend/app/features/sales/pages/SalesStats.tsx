import { Activity,AlertCircle,PackageCheck,RotateCcw,TrendingUp } from 'lucide-react';
import React,{ useState } from 'react';
import { AnalyticsAccountSelect } from '../../accounts/AnalyticsAccountSelect';
import SalesTrend from './SalesTrend';
import { TimeRange, validateCustomDateRange } from '../../../../dateRange';
import { useSalesStats } from '../hooks';
import { PageHeader } from '../../../../shared/ui/PageHeader';

/** StatCard 渲染销售统计卡片。 */
const StatCard: React.FC<{ /** title 表示卡片标题。 */ title: string; /** value 表示金额文本。 */ value: string; /** count 表示订单数文本。 */ count: string; /** icon 表示图标组件。 */ icon: React.ElementType; /** colorClass 表示主题色类名。 */ colorClass: string }> = ({ title, value, count, icon: Icon, colorClass }) => (
  <div className="ios-card p-6 rounded-xl flex flex-col justify-between hover:translate-y-[-4px] transition-all duration-300 h-full relative overflow-hidden group border-0">
    <div className={`absolute -right-6 -top-6 w-32 h-32 ${colorClass} opacity-10 rounded-full group-hover:scale-125 transition-transform duration-500 blur-2xl`}></div>
    <div className="flex justify-between items-start mb-6">
      <div className={`p-4 rounded-2xl ${colorClass} bg-opacity-10 backdrop-blur-sm`}>
        <Icon className={`w-6 h-6 ${colorClass.replace('bg-', 'text-')}`} />
      </div>
    </div>
    <div className="relative z-10">
      <h3 className="text-3xl font-extrabold text-gray-900 tracking-tight font-feature-settings-tnum">{value}</h3>
      <p className="text-gray-500 text-sm font-medium mt-1">{title}</p>
      <p className="text-gray-400 text-xs font-medium mt-0.5">{count}</p>
    </div>
  </div>
);

/** SalesStats 渲染销售统计页面。 */
const SalesStats: React.FC = () => {
  const [accountID, setAccountID] = useState('');
  // [timeRange, setTimeRange] 保存用户当前选中的范围标签，自定义标签在点击“应用”前不会改变已生效范围。
  const [timeRange, setTimeRange] = useState<TimeRange>('today');
  // [appliedRange, setAppliedRange] 保存真正用于请求的已生效范围，预设立即生效，自定义经校验后才生效。
  const [appliedRange, setAppliedRange] = useState<{ /** range 是已生效的范围类型。 */ range: TimeRange; /** startDate 是已生效的自定义起始日期。 */ startDate: string; /** endDate 是已生效的自定义结束日期。 */ endDate: string }>({ range: timeRange, startDate: '', endDate: '' });
  // [draftStartDate, setDraftStartDate] 保存自定义起始日期草稿，编辑时不触发请求。
  const [draftStartDate, setDraftStartDate] = useState('');
  // [draftEndDate, setDraftEndDate] 保存自定义结束日期草稿，编辑时不触发请求。
  const [draftEndDate, setDraftEndDate] = useState('');
  // [draftError, setDraftError] 保存自定义日期草稿的行内校验错误，不影响已加载的数据。
  const [draftError, setDraftError] = useState('');
  // sales 保存销售统计数据与加载状态。
  const sales = useSalesStats({ accountID, range: appliedRange.range, customStartDate: appliedRange.startDate, customEndDate: appliedRange.endDate });
  // { 解构得到当前 Hook 返回的状态和操作函数。
  const { data, error, refresh } = sales;

  // selectRange 处理范围标签点击：预设范围立即生效，自定义标签只切换输入区。
  const selectRange = (/* key 是被点击的范围标签。 */ key: TimeRange) => {
    setTimeRange(key);
    setDraftError('');
    if (key !== 'custom') setAppliedRange({ range: key, startDate: '', endDate: '' });
  };
  // applyCustomRange 校验并应用自定义日期；校验失败只提示，不清空已加载数据；范围未变时重新加载。
  const applyCustomRange = () => {
    // message 是自定义日期校验结果，空字符串表示合法。
    const message = validateCustomDateRange(draftStartDate, draftEndDate);
    setDraftError(message);
    if (message) return;
    if (appliedRange.range === 'custom' && appliedRange.startDate === draftStartDate && appliedRange.endDate === draftEndDate) {
      refresh();
      return;
    }
    setAppliedRange({ range: 'custom', startDate: draftStartDate, endDate: draftEndDate });
  };

  // timeRangeOptions 是预设时间范围选项。
  const timeRangeOptions = [
    { key: 'today' as TimeRange, label: '今天' },
    { key: 'yesterday' as TimeRange, label: '昨天' },
    { key: '3days' as TimeRange, label: '三天内' },
    { key: '7days' as TimeRange, label: '7天内' },
    { key: '30days' as TimeRange, label: '一个月内' },
    { key: 'custom' as TimeRange, label: '自定义' },
  ];
  // formatCurrency 格式化金额函数。
  const formatCurrency = (value: number) => `¥${Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

  return (
    <div className="min-w-0 space-y-8 animate-fade-in">
      {error && data && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-red-100 bg-red-50 px-4 py-3 text-sm text-red-700">
          <span>{error}</span>
          <button type="button" className="font-bold underline" onClick={refresh}>重试</button>
        </div>
      )}
      <PageHeader title="销售统计" description="销售额与已收货款按下单日期统计，实退金额按退款完成日期统计。"><AnalyticsAccountSelect value={accountID} onChange={setAccountID} /></PageHeader>

      {/* 时间范围选择 */}
      <div className="flex flex-wrap gap-2 p-2 bg-gray-100/50 rounded-2xl">
        {timeRangeOptions.map(/* 当前回调处理集合中的单个元素。 */ option => (
          <button
            key={option.key}
            aria-pressed={timeRange === option.key}
            onClick={/* 当前回调处理用户交互或异步状态变化。 */ () => selectRange(option.key)}
            className={`px-5 py-2.5 rounded-xl text-sm font-bold transition-all ${
              timeRange === option.key
                ? 'bg-brand text-white shadow-md'
                : 'bg-white text-gray-600 hover:text-ink hover:bg-gray-50'
            }`}
          >
            {option.label}
          </button>
        ))}
        {timeRange === 'custom' && (
          <>
            <input
              type="date"
              value={draftStartDate}
              onChange={/* 当前回调处理用户交互或异步状态变化。 */ e => setDraftStartDate(e.target.value)}
              className="px-3 py-2 rounded-xl text-sm border border-gray-200 focus:outline-none focus:ring-2 focus:ring-brand"
            />
            <span className="self-center text-gray-400">-</span>
            <input
              type="date"
              value={draftEndDate}
              onChange={/* 当前回调处理用户交互或异步状态变化。 */ e => setDraftEndDate(e.target.value)}
              className="px-3 py-2 rounded-xl text-sm border border-gray-200 focus:outline-none focus:ring-2 focus:ring-brand"
            />
            <button
              onClick={applyCustomRange}
              className="px-4 py-2 rounded-xl text-sm font-bold bg-contrast text-on-contrast hover:bg-contrast/90 transition-colors"
            >
              应用
            </button>
            {draftError && <span role="alert" className="self-center text-sm text-red-600">{draftError}</span>}
          </>
        )}
      </div>

      {!data && (
        error ? (
          <div className="p-8 flex flex-col items-center gap-3 text-red-600">
            <AlertCircle className="w-8 h-8" />
            <span>{error}</span>
            <button type="button" className="ios-btn-primary px-4 py-2 rounded-xl" onClick={refresh}>重新加载</button>
          </div>
        ) : (
          <div className="p-8 flex justify-center text-gray-400"><Activity className="w-8 h-8 animate-spin text-brand" /></div>
        )
      )}
      {data && (<>

      {/* 三项核心指标 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <StatCard
          title="销售额 (CNY)"
          value={formatCurrency(data.salesAmount)}
          count={`${data.salesOrders} 单（已发货 + 已完成）`}
          icon={TrendingUp}
          colorClass="bg-blue-500"
        />
        <StatCard
          title="已收货款 (CNY)"
          value={formatCurrency(data.receivedAmount)}
          count={`${data.receivedOrders} 单（已完成）`}
          icon={PackageCheck}
          colorClass="bg-green-500"
        />
        <StatCard
          title="实退金额 (CNY)"
          value={data.pendingRefunds && !data.refundedOrders ? "金额待同步" : formatCurrency(data.refundedAmount)}
          count={`${data.refundedOrders} 笔已核实${data.pendingRefunds ? ` · ${data.pendingRefunds} 条退款成功通知缺少金额` : ""}`}
          icon={RotateCcw}
          colorClass="bg-red-500"
        />
      </div>

      </>)}
      <SalesTrend accountID={accountID} />
      {data && (<>
      {/* 按日明细 */}
      <div className="ios-card p-0 rounded-xl border-0 bg-white overflow-hidden">
        <div className="p-6 border-b border-gray-50 bg-surface-muted">
          <h3 className="font-bold text-lg text-gray-900">按日明细</h3>
        </div>
        <div className="overflow-x-auto max-h-[400px]">
          {data.daily.length === 0 ? (
            <div className="flex items-center justify-center py-20 text-gray-400">暂无数据</div>
          ) : (
            <table className="w-full min-w-[640px] text-left border-collapse">
              <thead>
                <tr className="bg-white text-gray-400 text-xs font-bold uppercase tracking-wider border-b border-gray-50">
                  <th className="px-6 py-4">日期</th>
                  <th className="px-6 py-4 text-right">订单数</th>
                  <th className="px-6 py-4 text-right">销售额</th>
                  <th className="px-6 py-4 text-right">已收货款</th>
                  <th className="px-6 py-4 text-right">实退金额</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-50">
                {data.daily.map(/* 当前回调处理集合中的单个元素。 */ day => (
                  <tr key={day.date} className="hover:bg-gray-50/50 transition-colors">
                    <td className="px-6 py-4 text-sm font-bold text-gray-900">{day.date}</td>
                    <td className="px-6 py-4 text-sm text-right text-gray-700">{day.orderCount}</td>
                    <td className="px-6 py-4 text-sm text-right font-extrabold text-gray-900">{formatCurrency(day.salesAmount)}</td>
                    <td className="px-6 py-4 text-sm text-right text-green-600 font-bold">{formatCurrency(day.receivedAmount)}</td>
                    <td className="px-6 py-4 text-sm text-right text-red-600 font-bold">{day.pendingRefunds && !day.refundedAmount ? "金额待同步" : formatCurrency(day.refundedAmount)}{day.pendingRefunds ? <small className="ml-2 text-gray-500">{day.pendingRefunds} 条缺少金额</small> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
      </>)}
    </div>
  );
};

export default SalesStats;
