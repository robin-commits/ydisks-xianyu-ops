// @vitest-environment jsdom
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, test } from 'vitest';
import ItemList from './app/features/items/pages/ItemList';

test('同步商品紧邻添加商品并使用页头唯一的主按钮样式', /* 核对真实页头的动作位置和样式层级。 */ () => {
  // page 是尚未发起账号请求的商品页。
  const page = document.createElement('div');
  page.innerHTML = renderToStaticMarkup(createElement(ItemList, { onConfigureDelivery: () => {} }));
  // buttons 是标题操作区中按显示顺序排列的按钮。
  const header = page.querySelector('header')!;
  const buttons = [...header.querySelectorAll('button')];
  expect(buttons.map(/* button 是实际显示的操作。 */ button => button.textContent)).toEqual(['同步商品', '添加商品', '批量铺货', '发布商品']);
  expect(buttons[0].nextElementSibling).toBe(buttons[1]);
  expect([...header.querySelectorAll('button.ios-btn-primary')]).toEqual([buttons[0]]);
});
