import { setupRecipeActions } from './recipe-actions.mjs';
import { ingredientLine, portions } from './catalog.mjs?v=13.2';
import { recipeLink } from './recipe-document.mjs';

const row = JSON.parse(document.getElementById('recipe-document-data').textContent);
const tools = document.getElementById('recipe-page-tools');
const article = tools.closest('article');
const yieldLine = article.querySelector('header > p:last-child');
const ingredientList = article.querySelector(':scope > ul');
let count = row.servings;

for (const anchor of document.querySelectorAll('a[href^="/roulette/?dish="]')) {
  anchor.href = recipeLink(row.id, true).href;
}

const controls = document.createElement('div');
controls.className = 'recipe-page-servings';
controls.setAttribute('role', 'group');
controls.setAttribute('aria-label', 'Количество порций');
const less = Object.assign(document.createElement('button'), { type: 'button', textContent: '−' });
less.setAttribute('aria-label', 'Уменьшить количество порций');
const more = Object.assign(document.createElement('button'), { type: 'button', textContent: '+' });
more.setAttribute('aria-label', 'Увеличить количество порций');
const number = document.createElement('output');
number.setAttribute('aria-live', 'polite');
controls.append('Порции', less, number, more);
tools.before(controls);

function renderPortions() {
  number.value = String(count);
  less.disabled = count === 1;
  more.disabled = count === 24;
}

function adjust(by) {
  count += by;
  renderPortions();
  yieldLine.textContent = row.timing.total + ' мин · ' + portions(count) +
    (row.timing.wait ? ' · ожидание ' + row.timing.wait + ' мин' : '');
  const needsBasis = count !== row.servings && row.ingredients.some(item => item.scaling && item.amount !== null);
  basis.hidden = !needsBasis;
  [...ingredientList.children].forEach((li, index) => {
    const item = row.ingredients[index];
    const text = ingredientLine(item, row.servings, count);
    const marker = li.querySelector('sup');
    if (marker) li.replaceChildren(item.name, marker, text.slice(item.name.length));
    else li.textContent = text;
  });
}

const basis = document.createElement('p');
basis.textContent = 'КБЖУ на порцию указаны для базовой рецептуры.';
basis.hidden = true;
article.querySelector(':scope > dl').after(basis);
less.onclick = () => adjust(-1);
more.onclick = () => adjust(1);
renderPortions();
setupRecipeActions(tools, () => ({ row, count }));
