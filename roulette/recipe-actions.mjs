import { favorites } from './favorites.mjs';
import { recipeDocument, recipeLink } from './recipe-document.mjs';

window.addEventListener('afterprint', () => document.querySelector('.recipe-print')?.remove());

const el = (tag, text) => Object.assign(document.createElement(tag), { textContent: text ?? '' });

function link(text, href) {
  return Object.assign(el('a', text), { href });
}

function printable(recipe) {
  const sheet = el('article');
  sheet.className = 'recipe-print';
  const section = (title, items, tag = 'ul') => {
    const list = el(tag);
    for (const item of items) list.append(el('li', item));
    sheet.append(el('h2', title), list);
  };
  sheet.append(el('p', recipe.author));
  if (recipe.cuisine) sheet.append(el('p', recipe.cuisine));
  sheet.append(el('h1', recipe.title), el('p', recipe.portions + ' · ' + recipe.time));
  const figure = el('figure');
  const image = Object.assign(el('img'), { src: recipe.image.src, alt: recipe.image.alt });
  figure.append(image);
  if (recipe.photoNotes) figure.append(el('figcaption', recipe.photoNotes));
  sheet.append(figure);
  if (recipe.description) sheet.append(el('p', recipe.description));
  section('Расчётная пищевая ценность на порцию', recipe.values);
  for (const note of recipe.notes) sheet.append(el('p', note));
  section('Ингредиенты', recipe.ingredients);
  if (recipe.allergenNote) sheet.append(el('p', recipe.allergenNote));
  if (recipe.preparation) sheet.append(el('p', recipe.preparation));
  section('Приготовление', recipe.steps, 'ol');
  if (recipe.handling) sheet.append(el('p', recipe.handling));
  for (const [label, name, url, license, terms] of recipe.credits) {
    const credit = el('p', label + ' — ');
    credit.append(url ? link(name, url) : name);
    if (license) credit.append(', ', terms ? link(license, terms) : license);
    sheet.append(credit);
  }
  const references = el('p');
  references.append(link(recipe.path, recipe.url), document.createElement('br'), link('нутрициолог.online', recipe.site));
  sheet.append(references);
  document.querySelector('.recipe-print')?.remove();
  document.body.append(sheet);
  return image;
}

export function setupRecipeActions(container, state, { wheel = false, track = () => {} } = {}) {
  const controls = el('div');
  controls.className = 'recipe-action-buttons';
  const button = (text, onClick) => {
    const element = Object.assign(el('button', text), { type: 'button', className: 'secondary', onclick: onClick });
    controls.append(element);
    return element;
  };
  const message = el('p');
  message.className = 'recipe-action-message';
  message.setAttribute('role', 'status');
  const warning = el('p');
  warning.className = 'storage-warning';
  warning.setAttribute('role', 'status');
  let downloadUrl;
  const favorite = button('В избранное', () => {
    const row = state().row;
    if (!row) return;
    favorites.toggle(row.id);
    track('roulette_favorite');
  });

  const pdf = button('Скачать PDF', async () => {
    const { row, count } = state();
    if (!row) return;
    message.textContent = 'Готовим PDF…';
    pdf.disabled = true;
    try {
      const { createRecipePdf } = await import('./recipe-pdf.mjs');
      const blob = await createRecipePdf(recipeDocument(row, count));
      if (downloadUrl) URL.revokeObjectURL(downloadUrl);
      downloadUrl = URL.createObjectURL(blob);
      const save = link('Сохранить PDF', downloadUrl);
      save.download = row.title.replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').trim() + '.pdf';
      message.replaceChildren(save);
      save.click();
    } catch {
      message.textContent = 'PDF не удалось подготовить. Попробуйте ещё раз или распечатайте рецепт.';
    } finally {
      pdf.disabled = false;
    }
  });

  button('Распечатать', async () => {
    const { row, count } = state();
    if (!row) return;
    const image = printable(recipeDocument(row, count));
    try { await image.decode(); } catch { image.parentElement.hidden = true; }
    window.print();
  });

  button('Поделиться', async () => {
    const { row } = state();
    if (!row) return;
    const url = recipeLink(row.id, wheel);
    try {
      if (navigator.share) {
        await navigator.share({ title: row.title, url: url.href });
        track('roulette_share');
        return;
      }
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(url.href);
        track('roulette_share');
        message.textContent = 'Ссылка скопирована.';
        return;
      }
    } catch (error) { if (error.name === 'AbortError') return; }
    message.replaceChildren(link(url.href, url.href));
  });

  container.append(controls, warning, message);
  function refresh() {
    const saved = favorites.has(state().row?.id);
    favorite.setAttribute('aria-pressed', String(saved));
    favorite.textContent = saved ? 'В избранном' : 'В избранное';
    warning.textContent = favorites.warning;
    warning.hidden = !favorites.warning;
  }
  favorites.subscribe(refresh);
  return () => {
    if (downloadUrl) URL.revokeObjectURL(downloadUrl);
    downloadUrl = undefined;
    message.textContent = '';
    refresh();
  };
}
