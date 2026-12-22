import {sendWsJson} from './ws.js';

const panel = document.querySelector('[data-drawer-panel="whiteboard"]');
const status = panel.querySelector('[data-status]');
const templates = [
  [['LB','API Gateway'],['API Gateway','Service'],['Service','Cache'],['Service','DB']],
  [['API Gateway','Queue'],['Queue','Worker'],['Worker','DB']],
  [['API Gateway','Retriever'],['Retriever','Vector DB'],['Retriever','LLM']]
];
let edges = [];
let selected = null;
function render() {
  const list = panel.querySelector('[data-links]');
  list.replaceChildren();
  edges.forEach(([a,b], index) => {
    const remove = document.createElement('button');
    remove.className = 'block rounded-lg bg-slate-800 px-3 py-2';
    remove.textContent = a + ' → ' + b + '  ×';
    remove.title = 'Bağlantıyı kaldır';
    remove.onclick = () => {edges.splice(index,1);render();};
    list.append(remove);
  });
  status.textContent = selected ? selected + ' için hedefi seçin.' : 'İki bileşeni sırayla seçerek bağlayın.';
}
for (const label of new Set(templates.flat(2))) {
  const node = document.createElement('button');
  node.textContent = label;
  node.className = 'rounded-lg bg-indigo-600 px-3 py-2';
  node.onclick = () => {
    if (!selected) selected = label;
    else {
      if (selected !== label && edges.length < 60 && !edges.some(([a,b])=>a===selected && b===label)) edges.push([selected,label]);
      selected = null;
    }
    render();
  };
  panel.querySelector('[data-nodes]').append(node);
}
const template = panel.querySelector('[data-template]');
template.onchange = () => {edges = templates[template.selectedIndex].slice(); selected = null; render();};
template.onchange();
panel.querySelector('[data-clear]').onclick = () => {edges=[];selected=null;template.selectedIndex=-1;render();};
panel.querySelector('[data-submit]').onclick = () => {
  if (!edges.length) {status.textContent='En az bir bağlantı ekleyin.';return;}
  const diagram = {nodes:[...new Set(edges.flat())], edges};
  status.textContent = sendWsJson({type:'whiteboard_submission',diagram}) ? 'Mimari gönderildi.' : 'Göndermek için bağlantıyı ve konuşma sıranızı bekleyin.';
};
