// Native requests are limited to public platform pages. No remote HTML or
// scripts are executed in the WebView. Return only a credit or bounded hints from the requested post.
const MAX_PAGE = 4 * 1024 * 1024;
const EMBED_HEADERS = { 'User-Agent': 'SonicAM/1.3.2', Accept: 'text/html' };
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

function songHint(media) {
  const caption = media.edge_media_to_caption?.edges?.[0]?.node?.text;
  if (typeof caption !== 'string') return '';
  // Search only explicit music lines. Never treat a username or the entire
  // post caption as a song, or pass it to a catalog.
  const match = /(?:^|\n)\s*(?:(?:song|music|track|audio|bgm|soundtrack)(?:\s+(?:name|credit|credits))?\s*[:=-]|[🎵🎶🎧♫]\s*[:=-]?)\s*([^\n#@]{3,140})/iu.exec(caption);
  const cue = match?.[1]?.trim() || '';
  return /https?:|original (?:sound|audio)|^unknown\b/i.test(cue) ? '' : cue;
}

function instagramSource(media, index) {
  const edges = media.edge_sidecar_to_children?.edges;
  const slides = Array.isArray(edges) ? edges.map(edge => edge?.node) : [];
  const selected = index && slides.length ? slides[index - 1] : null;
  if (index && slides.length && !selected) return null;
  for (const item of selected ? [selected, media] : [media]) {
    const tag = item.clips_music_attribution_info;
    if (tag?.uses_original_audio || tag?.should_mute_audio || !item) continue;
    const asset = item.clips_metadata?.music_info?.music_asset_info || item.music_metadata?.music_info?.music_asset_info;
    const song = credit(tag?.song_name, tag?.artist_name) || credit(asset?.title, asset?.display_artist);
    if (song) return song;
  }
  const streams = [];
  for (const item of selected ? [selected] : [media, ...slides]) {
    if (item?.clips_music_attribution_info?.should_mute_audio) continue;
    const url = item?.video_url;
    if (typeof url === 'string' && url.length <= 8192 &&
        /^https:\/\/(?:[\w-]+\.)+(?:cdninstagram\.com|fbcdn\.net)\//i.test(url)) streams.push(url);
    if (streams.length === 3) break;
  }
  const query = songHint(media);
  return streams.length || query ? { streams, query } : null;
}

function instagramCredit(html, id, index) {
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
    return instagramSource(media, index);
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
    const alternate = 'https://www.instagram.com/p/' + id + '/embed/captioned/';
    pages = kind.startsWith('share') ? [base] : [base + 'embed/captioned/', kind === 'p' ? base + 'embed/' : alternate];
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
        return resolveSocialCredit({ platform, kind: dest[1].replace('reels', 'reel'), id: dest[2], index: target.index }, signal, request);
      }
      const html = await response.text();
      if (html.length > MAX_PAGE || signal.aborted) continue;
      const song = platform === 'youtube' ? youtubeCredit(html, id) : instagramCredit(html, id, target.index);
      if (song) return song;
    } catch { /* Timeout, consent page or unavailable post. Try the remaining source. */ }
  }
  return null;
}

module.exports = { youtubeCredit, instagramCredit, resolveSocialCredit };
