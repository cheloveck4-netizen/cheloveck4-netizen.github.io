import { displayNutritionValue, formatNutritionValue, ingredientLine, portions } from './catalog.mjs?v=13.2';

const site = 'https://нутрициолог.online/';
const numbers = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1, useGrouping: false });
const units = [['Калории', 'kcal', 'ккал'], ['Белки', 'protein', 'г'], ['Жиры', 'fat', 'г'], ['Углеводы', 'carbs', 'г']];
export const allergenNames = {
  milk:'молоко', egg:'яйца', fish:'рыба', crustacean:'ракообразные', mollusc:'моллюски',
  peanut:'арахис', nuts:'орехи', soy:'соя', sesame:'кунжут', mustard:'горчица',
  celery:'сельдерей', gluten:'злаки с глютеном', lupin:'люпин',
};

export function recipeLink(id, wheel = false, base = location.origin, query = location.search) {
  const url = new URL(wheel ? '/roulette/' : '/roulette/recipes/' + id + '.html', base);
  if (wheel) url.searchParams.set('dish', id);
  for (const [key, value] of new URLSearchParams(query)) {
    if (/^utm_/i.test(key)) url.searchParams.append(key, value);
  }
  return url;
}

function ingredientText(row, item, index, count) {
  const line = ingredientLine(item, row.servings, count);
  const flag = row.ingredientFlags?.[index];
  const allergen = flag?.codes.length ? ' (' + flag.codes.map(code => allergenNames[code]).join(', ') + ')' : '';
  const label = flag?.special ? ' Сверьте специальные указания на этикетке.' :
    flag?.checkLabel ? ' Сверьте состав на этикетке.' : '';
  return item.name + (allergen ? '*' : '') + line.slice(item.name.length) + allergen + label;
}

export function recipeDocument(row, count) {
  const nutrition = row.nutrition;
  const values = nutrition && units.map(([title, key, unit]) =>
    title + ' — ' + numbers.format(displayNutritionValue(key, nutrition[key])) + ' ' + unit);
  const changed = count !== row.servings && row.ingredients.some(item => item.scaling && item.amount !== null);
  const notes = [];
  if (nutrition) {
    notes.push('Приблизительные значения' + (changed ? ' для базовой рецептуры' : '') +
      (nutrition.excludesOptional && !nutrition.excludedItems ? ', без необязательных добавок.' : '.'));
    if (nutrition.range) notes.push('Расчётный диапазон — ' + units.map(([title, key, unit]) =>
      title.toLowerCase() + ' ' + formatNutritionValue(nutrition, key, numbers) + ' ' + unit).join(', ') + '.');
    if (nutrition.excludedItems?.length) notes.push('В расчёт не включены: ' + nutrition.excludedItems.join(', ') + '.');
    if (nutrition.fiber !== undefined) notes.push('Пищевые волокна — ' + numbers.format(nutrition.fiber) + ' г на порцию.');
    if (nutrition.photoNote) notes.push(nutrition.photoNote);
  }
  const photoNotes = row.image.placeholder ? 'Фото готовится' :
    row.image.origin === 'synthetic' ? 'Иллюстрация' : '';
  const credits = [
    [row.source.type === 'original' ? 'Автор рецепта' : 'Рецепт', row.source.credit || row.source.author,
      row.source.url, row.source.license, row.source.licenseUrl],
    [row.image.review === 'pending-original-review' ? 'Фото (сведения из прежнего каталога)' : 'Фото',
      row.image.credit, row.image.creditUrl, row.image.license, row.image.licenseUrl],
  ].filter(([, author]) => author);
  return {
    title: row.title,
    cuisine: row.displayCuisine || row.cuisine,
    description: row.description,
    time: row.timing ? 'До готовности ' + row.timing.total + ' мин' +
      (row.timing.wait ? ', из них ожидание ' + row.timing.wait + ' мин' : '') :
      'Подготовка и приготовление — ' + (row.prep + row.cook) + ' мин',
    portions: portions(count),
    image: row.image,
    photoNotes,
    values: values || ['Недостаточно данных для расчёта.'],
    notes,
    basis: nutrition?.estimateNotes || [],
    ingredients: row.ingredients.map((item, i) => ingredientText(row, item, i, count)),
    allergenNote: row.ingredientFlags?.some(flag => flag.codes.length) ?
      '* — ингредиенты, содержащие распространённые пищевые аллергены. Проверяйте состав готовых продуктов.' : '',
    preparation: row.timing?.ahead || row.rest,
    handling: row.handling,
    steps: row.editorialHold ? [row.editorialHold] : row.steps,
    credits,
    author: 'Наталья Чернова, врач-терапевт, нутрициолог',
    site,
    url: new URL('roulette/recipes/' + row.id + '.html', site).href,
    path: 'нутрициолог.online/roulette/recipes/' + row.id + '.html',
  };
}
