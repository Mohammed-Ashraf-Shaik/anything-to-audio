// Native requests are limited to public platform pages. No remote HTML or
// scripts are executed in the WebView. Only the matching music credit returns.
const MAX_PAGE = 4 * 1024 * 1024;
const EMBED_HEADERS = { 'User-Agent': 'SonicAM/1.3.1', Accept: 'text/html' };
const WATCH_HEADERS = {
  'Accept-Language': 'en-US,en;q=0.9',
  'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
};

function credit(title, artist, album) {
  const clean = s => typeof s === 'string' ? s.trim() : '';
  title = clean(title).replace(/(\[From "([^"]+)"\]) \(From "\2"\)$/i, '$1');
  artist = clean(artist);
  if (!title || !artist || title.length > 300 || artist.length > 500 ||
      /^(original (audio|sound)|unknown|audio unavailable)\b/i.test(title)) return null;
  return { title, artist, album: clean(album).slice(0, 300) };
}

function initialData(html, name) {
  const marker = new RegExp('(?:var\\s+' + name + '|window\\[["\']' + name + '["\']\\])\\s*=\\s*').exec(html);
  if (!marker) return null;
  const start = marker.index + marker[0].length;
  const end = html.indexOf('</script>', start);
  try { return JSON.parse(html.slice(start, end < 0 ? undefined : end).trim().replace(/;$/, '')); }
  catch { return null; }
}

function findCredit(root, read) {
  const stack = [root];
  while (stack.length) {
    const item = stack.pop();
    if (!item || typeof item !== 'object') continue;
    const result = read(item);
    if (result) return result;
    for (const key of Object.keys(item)) {
      if (typeof item[key] === 'object') stack.push(item[key]);
    }
  }
  return null;
}

function youtubeCredit(html, id) {
  const data = initialData(html, 'ytInitialData');
  const watchId = data?.currentVideoEndpoint?.watchEndpoint?.videoId;
  const playerId = initialData(html, 'ytInitialPlayerResponse')?.videoDetails?.videoId;
  if (!(watchId || playerId) || (watchId && watchId !== id) || (playerId && playerId !== id)) return null;

  // Only the current Short's music button, never the prefetched next Reel.
  const pivot = findCredit(data?.overlay?.reelPlayerOverlayRenderer, item => {
    if (item.iconImage?.clientResource?.imageName !== 'MUSIC_NOTE_SYMBOL') return null;
    const label = item.titleFormatted?.content;
    if (typeof label !== 'string') return null;
    const [title, ...artists] = label.split(' · ');
    const artist = artists.join(' · ');
    return credit(title, artist);
  });
  if (pivot) return pivot;

  // People, places and products can all use the same square card style.
  return findCredit(data?.engagementPanels, item => {
    const list = item.horizontalCardListRenderer;
    const header = list?.header?.richListHeaderRenderer?.title;
    if (header?.simpleText !== 'Music' || list.cards?.length !== 1) return null;
    const card = list.cards[0]?.videoAttributeViewModel;
    const song = credit(card?.title, card?.subtitle, card?.secondarySubtitle?.content);
    const art = card?.image?.sources?.[0]?.url;
    if (song && typeof art === 'string' && /^https:\/\/(?:yt3\.googleusercontent\.com|i\.ytimg\.com)\//i.test(art)) {
      song.cover_art = art;
    }
    return song;
  });
}

function instagramCredit(html, id) {
  // The embed nests a second JSON document inside the contextJSON string.
  const field = /"contextJSON"\s*:\s*"/g;
  let match;
  while ((match = field.exec(html))) {
    let end = field.lastIndex;
    while (end < html.length && html[end] !== '"') end += html[end] === '\\' ? 2 : 1;
    const raw = html.slice(field.lastIndex - 1, end + 1);
    field.lastIndex = end + 1;
    if (!raw.includes(id)) continue;
    let data;
    try { data = JSON.parse(JSON.parse(raw)); } catch { continue; }
    const media = data?.gql_data?.shortcode_media || data?.gql_data?.xdt_shortcode_media;
    if (media?.shortcode !== id) continue;
    const tag = media.clips_music_attribution_info;
    if (tag?.uses_original_audio || tag?.should_mute_audio) return null;
    const asset = media.clips_metadata?.music_info?.music_asset_info;
    return credit(tag?.song_name, tag?.artist_name) || credit(asset?.title, asset?.display_artist);
  }
  return null;
}

async function resolveSocialCredit(target, signal, request = fetch) {
  const { platform, id, kind } = target || {};
  if (typeof id !== 'string') return null;
  let pages;
  if (platform === 'youtube' && /^[\w-]{11}$/.test(id)) {
    pages = ['https://www.youtube.com/watch?v=' + id];
    if (kind === 'shorts') pages.push('https://www.youtube.com/shorts/' + id);
  } else if (platform === 'instagram' && /^[\w-]{5,32}$/.test(id) &&
             ['reel', 'p', 'tv', 'share/reel', 'share/p', 'share'].includes(kind)) {
    const base = 'https://www.instagram.com/' + kind + '/' + id + '/';
    pages = kind.startsWith('share') ? [base] : [base + 'embed/captioned/', base + 'embed/'];
  } else return null;

  for (const url of pages) {
    if (signal.aborted) break;
    try {
      const headers = platform === 'instagram' ? EMBED_HEADERS : WATCH_HEADERS;
      const response = await request(url, { signal, headers, credentials: 'omit' });
      if (!response.ok || signal.aborted) continue;
      if (platform === 'instagram' && kind.startsWith('share')) {
        const dest = /^https:\/\/(?:www\.)?instagram\.com\/(?:[\w.]+\/)?(reels?|p|tv)\/([\w-]{5,32})(?:[/?#]|$)/i.exec(response.url);
        if (!dest || /instagram\.com\/share\//i.test(response.url)) continue;
        return resolveSocialCredit({ platform, kind: dest[1].replace('reels', 'reel'), id: dest[2] }, signal, request);
      }
      const html = await response.text();
      if (html.length > MAX_PAGE || signal.aborted) continue;
      const song = platform === 'youtube' ? youtubeCredit(html, id) : instagramCredit(html, id);
      if (song) return song;
    } catch { /* Timeout, consent page or unavailable post. Try the remaining source. */ }
  }
  return null;
}

module.exports = { youtubeCredit, instagramCredit, resolveSocialCredit };
