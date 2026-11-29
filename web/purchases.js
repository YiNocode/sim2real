export function setupPurchases({$, element, notice}) {
  const model = $('purchase-model');
  const search = $('purchase-search');
  const dialog = $('purchase-dialog');
  const form = $('purchase-form');
  const fields = $('purchase-fields');
  const errorBox = $('purchase-error');
  const labels = {models:'机型',parts:'零件',orders:'采购记录'};
  let state = {models:[],parts:[],orders:[]};
  let editing;
  let refreshSequence = 0;
  const money = cents => cents === null ? '' : (cents / 100).toFixed(2);

  async function request(path = '', method = 'GET', data) {
    const response = await fetch('/api/purchases' + path, {
      method, headers:data ? {'Content-Type':'application/json'} : undefined,
      body:data ? JSON.stringify(data) : undefined,
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || '操作失败，请刷新后重试。');
    }
    return response.status === 204 ? null : response.json();
  }

  function button(label, action) {
    const node = element('button',label,'secondary');
    node.type = 'button';
    node.addEventListener('click',action);
    return node;
  }

  function field(name, label, value, options = {}) {
    const holder = element('label',label);
    const input = element(options.choices ? 'select' : 'input');
    input.name = name;
    if (options.choices) {
      input.append(...options.choices.map(([key,title]) => new Option(title,key)));
    } else {
      input.type = options.type || 'text';
      if (options.limit) input.maxLength = options.limit;
      if (options.min !== undefined) input.min = options.min;
      if (options.step) input.step = options.step;
    }
    input.required = Boolean(options.required);
    input.value = value ?? '';
    holder.append(input);
    fields.append(holder);
  }

  function edit(kind, record = {}) {
    editing = {kind, id:record.id};
    errorBox.textContent = '';
    fields.replaceChildren();
    $('purchase-title').textContent = (record.id ? '修改' : '添加') + labels[kind];
    if (kind === 'models') {
      field('name','机型名称',record.name,{required:true,limit:120});
    } else if (kind === 'parts') {
      field('model','所属机型',record.model || model.value,{choices:state.models.map(item => [item.id,item.name])});
      field('name','零件名称',record.name,{required:true,limit:120});
      field('spec','规格型号',record.spec,{limit:160});
    } else {
      field('quantity','本次数量',record.quantity,{type:'number',min:1,step:1,required:record.quantity !== null});
      field('status','采购状态',record.status || 'purchased',{choices:[['purchased','已购买'],['planned','待购买']]});
      field('vendor','购买渠道',record.vendor,{limit:500});
      field('amount','本笔总额（元）',record.amount == null ? '' : money(record.amount),{type:'number',min:0,step:'0.01'});
      field('day','采购日期',record.day ?? new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10),{type:'date'});
      field('notes','备注（例如订单号）',record.notes,{limit:500});
      editing.part = record.part;
      const updateRequired = () => {
        const paid = form.elements.status.value === 'purchased';
        for (const name of ['vendor','amount','day']) form.elements[name].required = paid;
      };
      form.elements.status.addEventListener('change',updateRequired);
      updateRequired();
    }
    dialog.showModal();
  }

  async function remove(kind, record, title) {
    if (!window.confirm(`确定删除${labels[kind]}「${title}」？`)) return;
    try {
      await request(`/${kind}/${record.id}`,'DELETE');
      await refresh();
      notice('已删除。');
    } catch (error) { notice(error.message,true); }
  }

  function render() {
    const current = state.models.find(item => item.id === model.value);
    $('purchase-model-actions').hidden = !current;
    const list = $('purchase-list');
    list.replaceChildren();
    const query = search.value.trim().toLocaleLowerCase();
    const parts = state.parts.filter(part => part.model === model.value &&
      `${part.name} ${part.spec}`.toLocaleLowerCase().includes(query));
    $('purchase-summary').textContent = current ? `${parts.length} 种零件` : '先添加一个机型。';
    if (current && !parts.length) list.append(element('p',query ? '未找到匹配的零件。' : '这个机型还没有零件。','empty'));
    const byPart = Map.groupBy ? Map.groupBy(state.orders, order => order.part) : new Map();
    if (!Map.groupBy) {
      for (const order of state.orders) {
        if (!byPart.has(order.part)) byPart.set(order.part,[]);
        byPart.get(order.part).push(order);
      }
    }
    for (const part of parts) {
      const group = element('details','','purchase-part');
      const orders = byPart.get(part.id) || [];
      const purchased = orders.filter(order => order.status === 'purchased');
      const quantity = purchased.reduce((total,order) => total + (order.quantity ?? 0),0);
      const unknown = purchased.some(order => order.quantity === null);
      const amount = purchased.reduce((total,order) => total + (order.amount ?? 0),0);
      const title = [part.name,part.spec].filter(Boolean).join(' · ');
      group.append(element('summary',`${title} · ${orders.length} 笔 · 已购 ${quantity} 件${unknown ? '（另有数量待补）' : ''} · 实付 ¥${money(amount)}`));
      const actions = element('div','','inline');
      actions.append(button('登记一笔采购',() => edit('orders',{part:part.id})),
        button('修改零件',() => edit('parts',part)),button('删除零件',() => remove('parts',part,title)));
      group.append(actions);
      if (!orders.length) group.append(element('p','暂无采购记录。','empty'));
      for (const order of orders) {
        const row = element('article','','record');
        const paid = order.status === 'purchased';
        row.append(element('h3',[order.day || '日期待补',paid ? '已购买' : '待购买',order.quantity ?? '数量待补'].join(' · ')),
          element('small',`${order.vendor || '渠道待补'} · ${order.amount === null ? '金额待补' : (paid ? '实付 ¥' : '预算 ¥') + money(order.amount)}`));
        if (order.notes) row.append(element('p',order.notes,'field-note'));
        row.append(button('修改记录',() => edit('orders',order)),
          button('删除记录',() => remove('orders',order,`${title} · ${order.day || '日期待补'}`)));
        group.append(row);
      }
      group.addEventListener('toggle',() => {
        if (group.open) expanded.add(part.id);
        else expanded.delete(part.id);
      });
      group.open = expanded.has(part.id);
      list.append(group);
    }
  }

  const expanded = new Set();
  async function refresh(preferred = model.value) {
    const sequence = ++refreshSequence;
    const records = await request();
    if (sequence !== refreshSequence) return;
    state = records;
    model.replaceChildren(...state.models.map(item => new Option(item.name,item.id)));
    if (state.models.some(item => item.id === preferred)) model.value = preferred;
    render();
  }

  form.addEventListener('submit',async event => {
    event.preventDefault();
    const {kind,id,part} = editing;
    const data = Object.fromEntries(new FormData(form));
    if (part) data.part = part;
    const submit = event.submitter;
    submit.disabled = true;
    errorBox.textContent = '';
    try {
      const saved = await request(`/${kind}${id ? '/' + id : ''}`,id ? 'PUT' : 'POST',data);
      if (kind === 'orders') expanded.add(part);
      dialog.close();
      await refresh(kind === 'models' ? saved.id : kind === 'parts' ? saved.model : model.value);
      notice('已保存。');
    } catch (error) {
      if (dialog.open) errorBox.textContent = error.message;
      else notice(error.message,true);
    } finally { submit.disabled = false; }
  });
  $('purchase-cancel').onclick = () => dialog.close();
  $('purchase-import').addEventListener('change',async event => {
    const input = event.target;
    const [file] = input.files;
    input.value = '';
    if (!file) return;
    input.disabled = true;
    try {
      if (file.size > 2 * 1024 ** 2) throw new Error('采购需求文件不能超过 2 MiB。');
      const data = JSON.parse(await file.text());
      if (data?.format !== 'sim2real-purchase-demand-v1') throw new Error('请选择教程编写器导出的采购需求文件。');
      const result = await request('/import','POST',data);
      await refresh(result.model || model.value);
      notice(result.duplicate ? '这份采购需求已经导入。' : `已登记 ${result.count} 条待采购需求。`);
    } catch (error) {
      notice(error instanceof SyntaxError ? '采购需求文件不是有效的 JSON。' : error.message,true);
    } finally { input.disabled = false; }
  });
  $('new-purchase-model').onclick = () => edit('models');
  $('edit-purchase-model').onclick = () => edit('models',state.models.find(item => item.id === model.value));
  $('delete-purchase-model').onclick = () => {
    const item = state.models.find(record => record.id === model.value);
    remove('models',item,item.name);
  };
  $('new-purchase-part').onclick = () => edit('parts');
  model.addEventListener('change',render);
  search.addEventListener('input',render);
  return {refresh};
}
