// @vitest-environment jsdom
import {fireEvent, render, screen, within} from '@testing-library/react';
import {expect, test, vi} from 'vitest';
import type {AccountDetail} from '../api';
import {ItemCopyModal} from './ItemCopyModal';

// 模拟已完成的原批次，测试不调用闲鱼发布接口。
vi.mock('../api',()=>({
 previewItemCopy:async()=>({batch:{id:'batch_test',status:'completed',rows:[{title:'资料',price:'0.99',quantity:1,cookie_id:'2',item_id:'200',status:'success'}]},rule_name:'付款规则',rule_enabled:true}),
 getShippingRules:async()=>[{id:54,cookie_id:'2',item_id:'200',trigger_type:'order_paid',name:'付款规则',enabled:true}],
 getItemPublishBatch:vi.fn(),startItemPublishBatch:vi.fn()
}));

test('同步完成后底部仅保留可操作的关闭按钮',async()=>{
 const close=vi.fn();
 render(<ItemCopyModal item={{id:1,cookie_id:'1',item_id:'100',item_title:'资料'}} accounts={[{id:'2',enabled:true,cookie_configured:true} as AccountDetail]} accountName={id=>id} onClose={close} onPublished={vi.fn()}/>);
 fireEvent.change(screen.getByRole('combobox'),{target:{value:'2'}});
 fireEvent.click(screen.getByRole('button',{name:'预览同步'}));
 await screen.findByText(/已核对规则 #54/);
 const footer=screen.getByRole('dialog').querySelector('footer')!;
 expect(within(footer).getAllByRole('button')).toHaveLength(1);
 fireEvent.click(within(footer).getByRole('button',{name:'关闭'}));
 expect(close).toHaveBeenCalledTimes(1);
});
