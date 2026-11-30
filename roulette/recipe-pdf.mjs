const vendor = new URL('./pdf-vendor/', import.meta.url);
let enginePromise;

async function fontFile(name) {
  const response = await fetch(new URL(name, vendor));
  if (!response.ok) throw Error('PDF font unavailable');
  const data = new Uint8Array(await response.arrayBuffer());
  let binary = '';
  for (let offset = 0; offset < data.length; offset += 8192) {
    binary += String.fromCharCode(...data.subarray(offset, offset + 8192));
  }
  return [name, btoa(binary)];
}

function engine() {
  if (!enginePromise) {
    enginePromise = Promise.all([
      import('./pdf-vendor/pdfmake.min.js'),
      fontFile('NotoSans-Regular.ttf'),
      fontFile('NotoSans-Bold.ttf'),
    ]).then(([, regular, bold]) => {
      const pdfMake = globalThis.pdfMake;
      pdfMake.addVirtualFileSystem(Object.fromEntries([regular, bold]));
      pdfMake.addFonts({ Noto: { normal: regular[0], bold: bold[0], italics: regular[0], bolditalics: bold[0] } });
      return pdfMake;
    }).catch(error => {
      enginePromise = undefined;
      throw error;
    });
  }
  return enginePromise;
}

async function photoData(source) {
  const image = new Image();
  image.src = source;
  await image.decode();
  const scale = Math.min(1, 880 / image.naturalWidth, 560 / image.naturalHeight);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(image.naturalWidth * scale);
  canvas.height = Math.round(image.naturalHeight * scale);
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL('image/jpeg', .87);
}

export async function createRecipePdf(recipe) {
  const [pdfMake, photo] = await Promise.all([engine(), photoData(recipe.image.src).catch(() => null)]);
  const h = text => ({ text, style: 'section', headlineLevel: 1 });
  const paragraph = text => ({ text, margin: [0, 0, 0, 6] });
  const list = (items, kind) => ({ [kind]: items.map(text => ({ text, margin: [0, 0, 0, 4] })), margin: [0, 0, 0, 5] });
  const link = (text, url) => ({ text, ...(url ? { link: url, decoration: 'underline', color: '#28543f' } : {}) });
  return pdfMake.createPdf({
    pageSize: 'A4',
    pageOrientation: 'portrait',
    pageMargins: [44, 36, 44, 47],
    info: { title: recipe.title, author: 'Наталья Чернова' },
    defaultStyle: { font: 'Noto', fontSize: 10.5, lineHeight: 1.18, color: '#26382c' },
    styles: {
      brand: { fontSize: 10, bold: true, color: '#32634a' },
      title: { fontSize: 25, bold: true, color: '#203e30', margin: [0, 2, 0, 8] },
      section: { fontSize: 14.5, bold: true, color: '#28543f', margin: [0, 11, 0, 5] },
      detail: { fontSize: 9, color: '#485648', margin: [0, 0, 0, 5] },
    },
    content: [
      { text: 'Что сегодня едим?', style: 'brand' },
      { text: recipe.author, style: 'detail' },
      ...(recipe.cuisine ? [paragraph(recipe.cuisine)] : []),
      { text: recipe.title, style: 'title' },
      paragraph(recipe.portions + ' · ' + recipe.time),
      ...(photo ? [{ image: photo, fit: [410, 150], alignment: 'center', margin: [0, 2, 0, 6] }] :
        [{ text: 'Изображение недоступно.', style: 'detail' }]),
      ...(recipe.photoNotes ? [{ text: recipe.photoNotes, style: 'detail', alignment: 'center' }] : []),
      ...(recipe.description ? [paragraph(recipe.description)] : []),
      h('Расчётная пищевая ценность на порцию'),
      { text: recipe.values.join('   ·   '), bold: true, margin: [0, 0, 0, 6] },
      ...recipe.notes.map(text => ({ text, style: 'detail' })),
      h('Ингредиенты'),
      list(recipe.ingredients, 'ul'),
      ...(recipe.allergenNote ? [{ text: recipe.allergenNote, style: 'detail' }] : []),
      h('Приготовление'),
      ...(recipe.preparation ? [paragraph(recipe.preparation)] : []),
      list(recipe.steps, 'ol'),
      ...(recipe.handling ? [paragraph(recipe.handling)] : []),
      ...recipe.credits.map(([label, name, url, license, terms]) => ({
        text: [label + ' — ', link(name, url), ...(license ? [', ', link(license, terms)] : [])],
        style: 'detail',
      })),
      { text: [link(recipe.path, recipe.url), '\n', link('нутрициолог.online', recipe.site)], style: 'detail', margin: [0, 6, 0, 0] },
      ...(recipe.basis.length ? [h('Основа расчёта'), ...recipe.basis.map(text => ({ text, style: 'detail' }))] : []),
    ],
    footer: (page, total) => ({
      columns: [{ text: 'Наталья Чернова' }, { text: page + ' / ' + total, alignment: 'right' }],
      fontSize: 9, color: '#526454', margin: [44, 10, 44, 0],
    }),
    pageBreakBefore(node, pages) {
      return node.headlineLevel === 1 && pages.getFollowingNodesOnPage().length === 0;
    },
  }).getBlob();
}
