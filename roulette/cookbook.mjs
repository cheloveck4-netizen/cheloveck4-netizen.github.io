import { favorites } from './favorites.mjs';

const labels = { all: 'Все', breakfast: 'Завтраки', lunch: 'Обеды', dinner: 'Ужины' };
const normalize = value => value.toLocaleLowerCase('ru').replaceAll('ё', 'е').trim();
const node = (tag, className, text) => Object.assign(document.createElement(tag), { className, textContent: text ?? '' });

export function setupCookbook(recipes, openRecipe) {
  const trigger = document.getElementById('cookbook-open');
  const count = document.getElementById('cookbook-count');
  const warning = document.getElementById('cookbook-warning');
  const dialog = document.getElementById('cookbook');
  const category = document.getElementById('cookbook-category');
  const search = document.getElementById('cookbook-search');
  const list = document.getElementById('cookbook-list');
  const status = document.getElementById('cookbook-status');
  for (const [value, text] of Object.entries(labels)) category.add(new Option(text, value));

  function render() {
    const saved = recipes.filter(row => favorites.has(row.id));
    count.textContent = String(saved.length);
    warning.textContent = favorites.warning;
    warning.hidden = !favorites.warning;
    if (!dialog.open) return;

    const query = normalize(search.value);
    const matches = saved.filter(row => (category.value === 'all' || category.value === row.cat) &&
      normalize(row.title).includes(query));
    status.textContent = !saved.length ? 'Здесь будут рецепты, которые вы добавите в избранное.' :
      !matches.length ? 'Рецепты не найдены. Измените поиск или категорию.' : 'Найдено: ' + matches.length;

    list.replaceChildren(...matches.map((row, index) => {
      const item = node('li', 'cookbook-item');
      const recipe = node('button', 'cookbook-recipe');
      recipe.type = 'button';
      const image = node('img', '');
      image.src = row.image.src;
      image.alt = '';
      image.width = image.height = 60;
      image.loading = 'lazy';
      image.decoding = 'async';
      const name = node('span', 'cookbook-name', row.title);
      recipe.append(image, name);
      recipe.onclick = () => openRecipe(row);

      const remove = node('button', 'cookbook-remove', '×');
      remove.type = 'button';
      remove.setAttribute('aria-label', 'Удалить из избранного: ' + row.title);
      remove.onclick = () => {
        favorites.toggle(row.id);
        const remaining = list.querySelectorAll('.cookbook-remove');
        (remaining[Math.min(index, remaining.length - 1)] || search).focus();
      };
      item.append(recipe, remove);
      return item;
    }));
  }

  trigger.onclick = () => { dialog.showModal(); render(); };
  dialog.querySelector('.close').onclick = () => dialog.close();
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  search.addEventListener('input', render);
  category.addEventListener('change', render);
  favorites.subscribe(render);
}
