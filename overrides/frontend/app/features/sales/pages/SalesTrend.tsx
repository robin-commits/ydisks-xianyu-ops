import { Activity,DollarSign } from 'lucide-react';
import { useState } from 'react';
import { Area,AreaChart,CartesianGrid,ResponsiveContainer,Tooltip,XAxis,YAxis } from 'recharts';
import { TimeRange, formatLocalDate, getDateRange, validateCustomDateRange } from '../../../../dateRange';
import { useSalesStats } from '../hooks';

/** 读取设计系统颜色变量。 */
const cssColor = (token: string, alpha?: number) => (
  alpha === undefined
    ? `rgb(var(--color-${token}))`
    : `rgb(var(--color-${token}) / ${alpha})`
);


export default function SalesTrend({ accountID }: {accountID: string}) {
  const [selected, setSelected] = useState<TimeRange>('7days');
  const [options, setOptions] = useState({range: '7days' as TimeRange, customStartDate: '', customEndDate: ''});
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [message, setMessage] = useState('');
  const { data, loading, error, refresh } = useSalesStats({...options, accountID});
  function select(range: TimeRange) {
    setSelected(range);
    setMessage('');
    if (range !== 'custom') setOptions({range, customStartDate: '', customEndDate: ''});
  }
  function apply() {
    const validation = validateCustomDateRange(start, end);
    setMessage(validation);
    if (!validation) setOptions({range: 'custom', customStartDate: start, customEndDate: end});
  }
  const rows = new Map(data?.daily.map(day => [day.date, day]));
  const bounds = getDateRange(options.range, new Date(), options.customStartDate, options.customEndDate);
  const first = new Date(bounds.startDate + 'T12:00:00');
  const last = new Date(bounds.endDate + 'T12:00:00');
  const dates: string[] = [];
  if (data && !loading && !error) {
    if (last.getTime() - first.getTime() <= 366 * 86400000) {
      for (const day = new Date(first); day <= last; day.setDate(day.getDate() + 1)) dates.push(formatLocalDate(day));
    } else {
      dates.push(...rows.keys());
    }
  }
  const chartData = dates.map(date => {
    const day = rows.get(date);
    return {name: date.slice(5), 销售额: day?.salesAmount ?? 0, 已收货款: day?.receivedAmount ?? 0, 实退金额: day?.pendingRefunds && !day.refundedAmount ? null : day?.refundedAmount ?? 0};
  });
  return (
      <section aria-label="按日趋势" className="ios-card p-5 sm:p-8 rounded-xl">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-xl font-bold text-gray-900">按日趋势</h3>
          <select aria-label="趋势时间范围" value={selected} onChange={e => select(e.target.value as TimeRange)} className="rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm">
            <option value="3days">近 3 天</option>
            <option value="7days">近 7 天</option><option value="30days">近 30 天</option><option value="custom">自选日期</option>
          </select>
        </div>
        {selected === 'custom' && <form className="mb-5 flex flex-wrap items-center gap-2 text-sm" onSubmit={e => { e.preventDefault(); apply(); }}>
          <input aria-label="趋势开始日期" type="date" className="rounded-lg border px-2 py-1" value={start} onChange={e => setStart(e.target.value)} />
          <span>至</span>
          <input aria-label="趋势结束日期" type="date" className="rounded-lg border px-2 py-1" value={end} onChange={e => setEnd(e.target.value)} />
          <button className="rounded-lg bg-contrast px-3 py-1 text-on-contrast">查看趋势</button>
          {message && <span role="alert">{message}</span>}
        </form>}
        <div className="h-[350px] w-full">
          {loading ? (
            <div className="h-full flex items-center justify-center text-gray-400">
              <Activity className="w-6 h-6 animate-spin mr-2" />
              加载中...
            </div>
          ) : error ? (<div role="alert">{error} <button onClick={refresh}>重试趋势</button></div>) : chartData.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center text-gray-400">
              <DollarSign className="w-16 h-16 mb-4 opacity-20" />
              <p className="text-lg font-medium">暂无销售数据</p>
              <p className="text-sm mt-2">所选时间范围内没有已发货、已完成或已取消的订单</p>
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData} margin={{ top: 10, right: 20, left: -20, bottom: 10 }}>
                <defs>
                  <linearGradient id="colorSales" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={cssColor('brand')} stopOpacity={0.5} />
                    <stop offset="95%" stopColor={cssColor('brand')} stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="colorReceived" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={cssColor('success-500')} stopOpacity={0.5} />
                    <stop offset="95%" stopColor={cssColor('success-500')} stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="colorRefunded" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={cssColor('danger-500')} stopOpacity={0.5} />
                    <stop offset="95%" stopColor={cssColor('danger-500')} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <XAxis dataKey="name" axisLine={false} tickLine={false} tick={{ fill: cssColor('neutral-400'), fontSize: 13, fontWeight: 500 }} height={38} tickMargin={8} minTickGap={12} interval="preserveStartEnd" />
                <YAxis axisLine={false} tickLine={false} tick={{ fill: cssColor('neutral-400'), fontSize: 13, fontWeight: 500 }} />
                <CartesianGrid vertical={false} stroke={cssColor('neutral-100')} strokeDasharray="3 3" />
                <Tooltip
                  contentStyle={{ backgroundColor: cssColor('white'), borderRadius: '8px', border: `1px solid ${cssColor('neutral-200')}`, boxShadow: 'var(--shadow-xl)', padding: '12px 16px' }}
                  labelStyle={{ color: cssColor('neutral-500'), fontWeight: 500 }}
                  itemStyle={{ color: cssColor('brand'), fontWeight: 600 }}
                  cursor={{ stroke: cssColor('brand'), strokeWidth: 2, strokeDasharray: '4 4' }}
                  formatter={/* value 是提示框当前数据点的原始金额。 */ value => [`¥${Number(value).toFixed(2)}`, '']}
                />
                <Area type="monotone" dataKey="销售额" stroke={cssColor('brand')} strokeWidth={3} fillOpacity={1} fill="url(#colorSales)" activeDot={{ r: 6 }} />
                <Area type="monotone" dataKey="已收货款" stroke={cssColor('success-500')} strokeWidth={3} fillOpacity={1} fill="url(#colorReceived)" activeDot={{ r: 6 }} />
                <Area type="monotone" dataKey="实退金额" stroke={cssColor('danger-500')} strokeWidth={3} fillOpacity={1} fill="url(#colorRefunded)" activeDot={{ r: 6 }} />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </div>
      </section>
  );
}
