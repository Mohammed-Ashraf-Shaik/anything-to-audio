/**
 * SonicAM Application Logic, Smart Backend Router & API Orchestration
 */

document.addEventListener('DOMContentLoaded', () => {
  const systemBadge = document.getElementById('systemBadge');
  systemBadge.addEventListener('click', SonicAPI.refresh);
  SonicAPI.refresh();

  function sendNative(data) {
    if (!window.ReactNativeWebView) return false;
    window.ReactNativeWebView.postMessage(JSON.stringify(data));
    return true;
  }

  // Keep the optional video parser out of the startup document. The APK
  // provides the code locally, only for a file that needs clipping.
  function loadAudioReader(signal) {
    if (window.sonicamAudioClip || !window.ReactNativeWebView) return Promise.resolve();
    return new Promise(resolve => {
      const finish = () => {
        clearTimeout(timer);
        signal.removeEventListener('abort', finish);
        window.removeEventListener('sonicam-reader-ready', finish);
        resolve();
      };
      const timer = setTimeout(finish, 8000);
      signal.addEventListener('abort', finish, { once: true });
      window.addEventListener('sonicam-reader-ready', finish);
      sendNative({ type: 'LOAD_AUDIO_READER' });
    });
  }

  // Initialize Visualizer
  const visualizer = new SonicVisualizer('visualizerCanvas');

  // DOM Elements
  const tabButtons = document.querySelectorAll('.tab-btn');
  const tabPanes = document.querySelectorAll('.tab-pane');

  // URL Mode Elements
  const urlForm = document.getElementById('urlForm');
  const urlInput = document.getElementById('urlInput');
  const btnClearUrl = document.getElementById('btnClearUrl');
  const btnPasteUrl = document.getElementById('btnPasteUrl');
  const sampleTags = document.querySelectorAll('.sample-tag');
  const btnTogglePlatforms = document.getElementById('btnTogglePlatforms');
  const platformHubCard = document.getElementById('platformHubCard');
  const platformHubBody = document.getElementById('platformHubBody');

  // File Upload Elements
  const dropzone = document.getElementById('dropzone');
  const fileInput = document.getElementById('fileInput');
  const btnBrowseFile = document.getElementById('btnBrowseFile');
  const dropzonePrompt = document.getElementById('dropzonePrompt');
  const fileSelectedCard = document.getElementById('fileSelectedCard');
  const selectedFileName = document.getElementById('selectedFileName');
  const selectedFileSize = document.getElementById('selectedFileSize');
  const fileTypeIcon = document.getElementById('fileTypeIcon');
  const btnClearFile = document.getElementById('btnClearFile');
  const btnDetectFile = document.getElementById('btnDetectFile');

  // Microphone Elements
  const btnRecordMic = document.getElementById('btnRecordMic');
  const micRadarBox = document.querySelector('.mic-radar-box');
  const micStatusText = document.getElementById('micStatusText');
  const micTimer = document.getElementById('micTimer');

  // Pipeline Elements
  const pipelineSection = document.getElementById('pipelineSection');
  const pipelineHeading = document.getElementById('pipelineHeading');
  const pipelineElapsed = document.getElementById('pipelineElapsed');
  const btnCancelPipeline = document.getElementById('btnCancelPipeline');
  // Result Showcase Elements
  const resultSection = document.getElementById('resultSection');
  const resultBackdropGlow = document.getElementById('resultBackdropGlow');
  const coverArtContainer = document.querySelector('.cover-art-container');
  const albumCoverImg = document.getElementById('albumCoverImg');
  const genreBadge = document.getElementById('genreBadge');
  const matchSourceBadge = document.getElementById('matchSourceBadge');
  const songTitle = document.getElementById('songTitle');
  const songArtist = document.getElementById('songArtist');
  const songAlbum = document.getElementById('songAlbum');
  const songYear = document.getElementById('songYear');
  const pillRelease = document.getElementById('pillRelease');
  const songLabel = document.getElementById('songLabel');
  const pillLabel = document.getElementById('pillLabel');
  const matchOffsetTag = document.getElementById('matchOffsetTag');
  const btnCopySongTitle = document.getElementById('btnCopySongTitle');
  const copyTooltip = document.getElementById('copyTooltip');

  // Preview Player Elements
  const previewPlayerBox = document.getElementById('previewPlayerBox');
  const audioPreviewElement = document.getElementById('audioPreviewElement');
  const btnPlayPreview = document.getElementById('btnPlayPreview');
  const playIcon = btnPlayPreview.querySelector('.play-icon');
  const pauseIcon = btnPlayPreview.querySelector('.pause-icon');
  const playerCurrentTime = document.getElementById('playerCurrentTime');
  const progressBarContainer = document.getElementById('progressBarContainer');
  const progressBarFill = document.getElementById('progressBarFill');
  const btnMute = document.getElementById('btnMute');
  const btnLoopAudio = document.getElementById('btnLoopAudio');

  // Streaming & Lyrics Elements
  const linkSpotify = document.getElementById('linkSpotify');
  const linkApple = document.getElementById('linkApple');
  const linkYtMusic = document.getElementById('linkYtMusic');
  const linkShazam = document.getElementById('linkShazam');
  const lyricsAccordion = document.getElementById('lyricsAccordion');
  const btnToggleLyrics = document.getElementById('btnToggleLyrics');
  const lyricsContent = document.getElementById('lyricsContent');
  const lyricsText = document.getElementById('lyricsText');
  const btnCopyLyrics = document.getElementById('btnCopyLyrics');
  const btnShareSong = document.getElementById('btnShareSong');
  const btnIdentifyAnother = document.getElementById('btnIdentifyAnother');

  // Not Found Elements
  const notFoundSection = document.getElementById('notFoundSection');
  const notFoundMessage = document.getElementById('notFoundMessage');
  const fallbackBox = document.getElementById('fallbackBox');
  const fallbackTitle = document.getElementById('fallbackTitle');
  const fallbackArtist = document.getElementById('fallbackArtist');
  const btnSearchFallbackHint = document.getElementById('btnSearchFallbackHint');
  const btnRetryNotFound = document.getElementById('btnRetryNotFound');
  const btnSwitchToFile = document.getElementById('btnSwitchToFile');
  const btnSwitchToMic = document.getElementById('btnSwitchToMic');

  // History Elements
  const btnOpenHistory = document.getElementById('btnOpenHistory');
  const btnCloseHistory = document.getElementById('btnCloseHistory');
  const historyDrawer = document.getElementById('historyDrawer');
  const drawerBackdrop = document.getElementById('drawerBackdrop');
  const historySearchWrap = document.getElementById('historySearchWrap');
  const historySearchInput = document.getElementById('historySearchInput');
  const historyList = document.getElementById('historyList');
  const historyEmpty = document.getElementById('historyEmpty');
  const historyCounter = document.getElementById('historyCounter');
  const btnExportHistory = document.getElementById('btnExportHistory');
  const btnClearHistory = document.getElementById('btnClearHistory');
  const toastNotification = document.getElementById('toastNotification');

  // State Variables
  let selectedFile = null;
  let pipelineTimerInterval = null;
  let pipelineStartTime = 0;
  let activeJob = null;
  let recording = null;
  const detectButtons = document.querySelectorAll('#btnDetectUrl, #btnDetectFile, #btnPasteUrl, .sample-tag, #btnClearFile');
  let activeFallbackHint = null;
  let historyItems = loadHistoryFromStorage();

  function loadHistoryFromStorage() {
    try {
      const parsed = JSON.parse(localStorage.getItem('sonic_history') || '[]');
      return Array.isArray(parsed) ? parsed.filter(item => item && typeof item.title === 'string' && typeof item.artist === 'string').slice(0, 25) : [];
    } catch (_) {
      return [];
    }
  }

  function persistHistoryToStorage() {
    try {
      localStorage.setItem('sonic_history', JSON.stringify(historyItems));
    } catch (_) {}
  }

  function showToast(message, duration = 2400) {
    if (!toastNotification) return;
    toastNotification.textContent = message;
    toastNotification.classList.remove('hidden');
    clearTimeout(window.__toastTimer);
    window.__toastTimer = setTimeout(() => {
      toastNotification.classList.add('hidden');
    }, duration);
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {}
    }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    } catch (_) {
      return false;
    }
  }

  // Initialize History UI
  updateHistoryUI();

  // ==========================================
  // Tab Switching & Collapsible Platform Hub
  // ==========================================
  tabButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      tabButtons.forEach(b => {
        b.classList.remove('active');
        b.setAttribute('aria-selected', 'false');
      });
      tabPanes.forEach(p => p.classList.remove('active'));

      btn.classList.add('active');
      btn.setAttribute('aria-selected', 'true');
      const targetPane = document.getElementById(btn.getAttribute('data-target'));
      if (targetPane) targetPane.classList.add('active');

      if (targetPane && targetPane.id !== 'tabMic') discardRecording();
    });
  });

  if (btnTogglePlatforms && platformHubCard && platformHubBody) {
    btnTogglePlatforms.addEventListener('click', () => {
      const isOpen = platformHubCard.classList.toggle('open');
      platformHubBody.classList.toggle('hidden', !isOpen);
      btnTogglePlatforms.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    });
  }

  // ==========================================
  // URL Input & Platform Detection
  // ==========================================
  const platformDetectedPill = document.getElementById('platformDetectedPill');
  const detectedPlatformName = document.getElementById('detectedPlatformName');
  const detectedPlatformStatus = document.getElementById('detectedPlatformStatus');
  const platTabs = document.querySelectorAll('.plat-tab');
  const platChips = document.querySelectorAll('.plat-chip');

  const PLATFORMS_MAP = [
    { name: 'YouTube & Shorts', match: /youtube\.com|youtu\.be/i, domain: 'youtube.com' },
    { name: 'TikTok', match: /tiktok\.com/i, domain: 'tiktok.com' },
    { name: 'Instagram Reels & Posts', match: /instagram\.com|instagr\.am/i, domain: 'instagram.com' },
    { name: 'X (Twitter)', match: /twitter\.com|x\.com|t\.co/i, domain: 'x.com' },
    { name: 'Threads', match: /threads\.net/i, domain: 'threads.net' },
    { name: 'Facebook Watch & Posts', match: /facebook\.com|fb\.watch|fb\.com/i, domain: 'facebook.com' },
    { name: 'Snapchat', match: /snapchat\.com/i, domain: 'snapchat.com' },
    { name: 'LinkedIn', match: /linkedin\.com/i, domain: 'linkedin.com' },
    { name: 'Pinterest', match: /pinterest\.com|pin\.it/i, domain: 'pinterest.com' },
    { name: 'Tumblr', match: /tumblr\.com/i, domain: 'tumblr.com' },
    { name: 'Twitch', match: /twitch\.tv/i, domain: 'twitch.tv' },
    { name: 'Vimeo', match: /vimeo\.com/i, domain: 'vimeo.com' },
    { name: 'Rumble', match: /rumble\.com/i, domain: 'rumble.com' },
    { name: 'Kick', match: /kick\.com/i, domain: 'kick.com' },
    { name: 'Dailymotion', match: /dailymotion\.com|dai\.ly/i, domain: 'dailymotion.com' },
    { name: 'Bilibili', match: /bilibili\.com|b23\.tv/i, domain: 'bilibili.com' },
    { name: 'Kuaishou', match: /kuaishou\.com|kwai\.com/i, domain: 'kuaishou.com' },
    { name: 'SoundCloud', match: /soundcloud\.com|snd\.sc/i, domain: 'soundcloud.com' },
    { name: 'Spotify', match: /open\.spotify\.com|spotify\.link/i, domain: 'open.spotify.com' },
    { name: 'Apple Music', match: /music\.apple\.com|itunes\.apple\.com/i, domain: 'music.apple.com' },
    { name: 'Deezer', match: /deezer\.com|deezer\.page\.link/i, domain: 'deezer.com' },
    { name: 'Bandcamp', match: /bandcamp\.com/i, domain: 'bandcamp.com' },
    { name: 'Mixcloud', match: /mixcloud\.com/i, domain: 'mixcloud.com' },
    { name: 'Shazam', match: /shazam\.com/i, domain: 'shazam.com' },
    { name: 'Telegram', match: /t\.me|telegram\.org|telegram\.me/i, domain: 't.me' },
    { name: 'Discord', match: /discord\.com|discordapp\.com|discord\.gg|discordapp\.net/i, domain: 'discord.com' },
    { name: 'WhatsApp', match: /whatsapp\.com|wa\.me/i, domain: 'whatsapp.com' },
    { name: 'Messenger', match: /messenger\.com|m\.me/i, domain: 'messenger.com' },
    { name: 'Signal', match: /signal\.org|signal\.group/i, domain: 'signal.org' },
    { name: 'WeChat', match: /wechat\.com|weixin\.qq\.com/i, domain: 'wechat.com' },
    { name: 'LINE', match: /line\.me/i, domain: 'line.me' },
    { name: 'Viber', match: /viber\.com/i, domain: 'viber.com' },
    { name: 'QQ', match: /qq\.com/i, domain: 'qq.com' },
    { name: 'Slack', match: /slack\.com/i, domain: 'slack.com' },
    { name: 'Reddit', match: /reddit\.com|redd\.it|v\.redd\.it/i, domain: 'reddit.com' },
    { name: 'Quora', match: /quora\.com/i, domain: 'quora.com' },
    { name: 'Medium', match: /medium\.com/i, domain: 'medium.com' },
    { name: 'Stack Overflow', match: /stackoverflow\.com/i, domain: 'stackoverflow.com' },
    { name: 'Substack', match: /substack\.com/i, domain: 'substack.com' },
    { name: 'Hacker News', match: /news\.ycombinator\.com/i, domain: 'news.ycombinator.com' },
    { name: 'Bluesky', match: /bsky\.app|bsky\.social/i, domain: 'bsky.app' },
    { name: 'Mastodon', match: /mastodon|mstdn/i, domain: 'mastodon.social' },
    { name: 'Lemmy', match: /lemmy/i, domain: 'lemmy.world' },
    { name: 'Pixelfed', match: /pixelfed/i, domain: 'pixelfed.social' },
    { name: 'Nostr', match: /primal\.net|snort\.social|nostr/i, domain: 'primal.net' },
    { name: 'Sina Weibo', match: /weibo\.com|weibo\.cn/i, domain: 'weibo.com' },
    { name: 'Xiaohongshu (RedNote)', match: /xiaohongshu\.com|xhslink\.com/i, domain: 'xiaohongshu.com' },
    { name: 'Douyin', match: /douyin\.com|iesdouyin\.com/i, domain: 'douyin.com' },
    { name: 'VK / VKontakte', match: /vk\.com|vkontakte\.ru/i, domain: 'vk.com' },
    { name: 'Odnoklassniki (OK.ru)', match: /ok\.ru|odnoklassniki\.ru/i, domain: 'ok.ru' },
    { name: 'ShareChat', match: /sharechat\.com/i, domain: 'sharechat.com' },
    { name: 'Moj', match: /mojapp\.in/i, domain: 'mojapp.in' },
    { name: 'Josh', match: /myjosh\.in/i, domain: 'myjosh.in' },
    { name: 'Mixi', match: /mixi\.jp/i, domain: 'mixi.jp' },
    { name: 'KakaoTalk', match: /kakao\.com|kakaocdn\.net/i, domain: 'kakao.com' },
    { name: 'GitHub', match: /github\.com|raw\.githubusercontent\.com/i, domain: 'github.com' },
    { name: 'Goodreads', match: /goodreads\.com/i, domain: 'goodreads.com' },
    { name: 'Letterboxd', match: /letterboxd\.com/i, domain: 'letterboxd.com' },
    { name: 'Strava', match: /strava\.com/i, domain: 'strava.com' },
    { name: 'BeReal', match: /bereal\.com|bere\.al/i, domain: 'bereal.com' },
    { name: 'Untappd', match: /untappd\.com/i, domain: 'untappd.com' },
    { name: 'ArtStation', match: /artstation\.com/i, domain: 'artstation.com' },
    { name: 'DeviantArt', match: /deviantart\.com/i, domain: 'deviantart.com' },
    { name: 'Direct Media Stream', match: /\.(?:mp4|webm|mov|m4v|mkv|avi|mp3|wav|m4a|flac|ogg|opus|aac)(?:\?|$)/i, domain: 'direct' },
  ];

  for (const platform of PLATFORMS_MAP) {
    platform.host = new RegExp('(?:^|\\.)(?:' + platform.match.source + ')$', 'i');
  }

  function detectPlatformFromInput(val) {
    if (!val || !val.trim()) return null;
    const { url } = SonicAPI.parseInput(val);
    if (!url) return { name: 'Song or artist', isSearch: true };
    for (const p of PLATFORMS_MAP) {
      if (p.domain === 'direct') {
        if (p.match.test(url.pathname)) return p;
      } else if (p.host.test(url.hostname)) return p;
    }
    return { name: 'Web link', domain: 'web' };
  }

  function updatePlatformDetectionUI() {
    const val = urlInput ? urlInput.value : '';
    if (btnClearUrl) {
      btnClearUrl.classList.toggle('hidden', val.trim().length === 0);
    }

    const plat = detectPlatformFromInput(val);
    platformDetectedPill.parentElement.classList.toggle('hidden', Boolean(window.SONICAM_IS_MOBILE_APP && !plat));
    document.querySelector('#btnDetectUrl .btn-text').textContent = plat && plat.isSearch ? 'Search for song' :
      window.SONICAM_IS_MOBILE_APP ? 'Identify song' : 'Detect Song From Link';
    platChips.forEach(c => c.classList.remove('active-detected'));

    if (plat && platformDetectedPill && detectedPlatformName && detectedPlatformStatus) {
      if (plat.isSearch) {
        platformDetectedPill.classList.add('is-search-mode');
        detectedPlatformName.textContent = 'Song or artist';
        detectedPlatformStatus.textContent = 'Search';
      } else {
        platformDetectedPill.classList.remove('is-search-mode');
        detectedPlatformName.textContent = plat.name;
        detectedPlatformStatus.textContent = 'Link';
      }
      platformDetectedPill.classList.remove('hidden');

      if (plat.domain) {
        const matchingChip = document.querySelector(`.plat-chip[data-domain="${plat.domain}"]`);
        if (matchingChip) {
          matchingChip.classList.add('active-detected');
        }
      }
    } else if (platformDetectedPill) {
      platformDetectedPill.classList.add('hidden');
    }
  }

  if (urlInput) {
    urlInput.addEventListener('input', updatePlatformDetectionUI);
    urlInput.addEventListener('paste', () => setTimeout(updatePlatformDetectionUI, 50));
  }

  if (btnClearUrl && urlInput) {
    btnClearUrl.addEventListener('click', () => {
      urlInput.value = '';
      updatePlatformDetectionUI();
      urlInput.focus();
    });
  }

  function pasteInput(text) {
    if (activeJob || recording) return;
    urlInput.value = (text || '').trim();
    updatePlatformDetectionUI();
    if (urlInput.value) submitUrlRecognition();
    else {
      urlInput.focus();
      showToast('Copy a link or song title, then tap Paste.');
    }
  }

  window.addEventListener('sonicam-paste', event => pasteInput(event.detail));
  btnPasteUrl.addEventListener('click', async () => {
    if (sendNative({ type: 'PASTE' })) return;
    try {
      pasteInput(await navigator.clipboard.readText());
    } catch (_) {
      showToast('Long press the input to paste a link or title.');
      urlInput.focus();
    }
  });

  platTabs.forEach(tab => {
    tab.addEventListener('click', () => {
      platTabs.forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      const cat = tab.getAttribute('data-cat');
      platChips.forEach(chip => {
        if (cat === 'all' || chip.getAttribute('data-cat') === cat) {
          chip.classList.remove('dimmed');
          chip.style.display = 'inline-flex';
        } else {
          chip.classList.add('dimmed');
          chip.style.display = 'none';
        }
      });
    });
  });

  platChips.forEach(chip => {
    chip.addEventListener('click', () => {
      const name = chip.textContent.trim();
      const domain = chip.getAttribute('data-domain');
      showToast(
        domain === 'direct'
          ? 'Drop or paste any direct MP4, WEBM, MOV, MP3, or WAV link!'
          : `Paste any ${name} post, video, audio or reel link into the box!`
      );
      if (urlInput) urlInput.focus();
    });
  });

  sampleTags.forEach(tag => {
    tag.addEventListener('click', () => {
      const sample = tag.getAttribute('data-sample');
      if (sample) {
        urlInput.value = sample;
        updatePlatformDetectionUI();
        submitUrlRecognition();
      }
    });
  });

  async function lookupInstagram(source, signal) {
    let unmatched = null;
    if (source.streams && source.streams.length) {
      setProgress('Checking the post for audio…');
      await loadAudioReader(signal);
      for (const url of source.streams.slice(0, 3)) {
        SonicAPI.checkCancelled(signal);
        if (!window.sonicamAudioClip) break;
        try {
          const clip = await window.sonicamAudioClip(url, signal);
          if (!clip || clip.size < 1000) continue;
          const body = new FormData();
          body.append('file', clip, clip.name);
          setProgress('Identifying the audio in this post…');
          const result = await SonicAPI.recognize('/api/recognize/file', { method: 'POST', body }, signal, clip.size);
          if (result.matched && result.match_source === 'acoustic_fingerprint') {
            return { ...result, localAudio: clip, audioLabel: 'Reel audio' };
          }
          if (!result.matched) unmatched = result;
        } catch (_) {
          SonicAPI.checkCancelled(signal);
        }
      }
    }
    if (source.query) {
      setProgress('Checking catalog information…');
      try {
        const result = await lookupCatalog(source.query, signal, true);
        if (result.matched) return result;
      } catch (_) {
        SonicAPI.checkCancelled(signal);
      }
    }
    // A completed fingerprint scan already checked the clip. Avoid submitting
    // the same post again after a genuine no-match response.
    return unmatched;
  }

  function submitUrlRecognition() {
    const raw = urlInput.value.trim();
    if (!raw) {
      showToast('Paste a link or enter a song title first');
      urlInput.focus();
      return;
    }
    const { url, query } = SonicAPI.parseInput(raw);
    const value = url ? url.href : query;
    urlInput.value = value;
    updatePlatformDetectionUI();
    urlInput.blur();
    runDetection(url ? 'Opening media link…' : 'Searching for your song…', async signal => {
      setProgress(url ? 'Checking the link for music…' : 'Matching song titles and artists…');
      const target = SonicAPI.socialTarget(url);
      if (target && target.collection) {
        throw new Error('Share one video, Short or Reel from this page to identify its music.');
      }
      const media = await SonicAPI.nativeCredit(target, signal);
      SonicAPI.checkCancelled(signal);
      if (media && media.title && media.artist) {
        return { success: true, matched: true, match_source: 'content_id', song: media };
      }
      if (media && target.platform === 'instagram') {
        const result = await lookupInstagram(media, signal);
        if (result) return result;
      }
      try {
        const result = await SonicAPI.recognize('/api/recognize/url', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: value, ...(target && target.platform === 'instagram' ? { include_clip: true } : {}) }),
        }, signal);
        // Older servers called any square YouTube card a music credit,
        // including the people in a video. Never put those in song history.
        if (target && target.platform === 'youtube' && result.match_source === 'content_id' &&
            (!result.source_info || result.source_info.credit_media_id !== target.id)) {
          return { matched: false, message: 'No verified music credit. Try a clip or recording with the song playing.' };
        }
        return result;
      } catch (error) {
        SonicAPI.checkCancelled(signal);
        if (!navigator.onLine || (!error.retry && error.status !== 422)) throw error;
        setProgress('Checking catalog information…');
        if (!url) return lookupCatalog(value, signal);
        if (target && target.platform === 'youtube' && target.kind !== 'shorts') {
          const result = await lookupYouTube(target.id, signal);
          if (result) return result;
        }
        throw error;
      }
    });
  }

  urlForm.addEventListener('submit', (e) => {
    e.preventDefault();
    submitUrlRecognition();
  });

  // ==========================================
  // File Upload Handlers (Drag & Drop)
  // ==========================================
  btnBrowseFile.addEventListener('click', (e) => {
    e.stopPropagation();
    fileInput.click();
  });

  dropzone.addEventListener('click', e => {
    if (e.target === fileInput) return;
    if (!selectedFile && !activeJob) fileInput.click();
  });

  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('dragover');
  });

  ['dragleave', 'dragend'].forEach(type => {
    dropzone.addEventListener(type, () => dropzone.classList.remove('dragover'));
  });

  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      handleFileSelected(e.dataTransfer.files[0]);
    }
  });

  fileInput.addEventListener('change', () => {
    if (fileInput.files && fileInput.files.length > 0) {
      handleFileSelected(fileInput.files[0]);
    }
  });

  function handleFileSelected(file) {
    if (activeJob) return;
    fileInput.value = '';
    if (!file.size) return showToast('That file is empty. Choose a different one.');
    if (file.size > 100 * 1024 * 1024) return showToast('Choose a file up to 100 MB.');
    selectedFile = file;
    selectedFileName.textContent = file.name;
    selectedFileSize.textContent = formatBytes(file.size);

    const ext = file.name.includes('.') ? file.name.split('.').pop().toLowerCase() : '';
    const isVideo = ['mp4', 'mkv', 'mov', 'avi', 'webm', 'flv', 'wmv', 'm4v', '3gp'].includes(ext);
    fileTypeIcon.textContent = isVideo ? '🎬' : '🎵';

    dropzonePrompt.classList.add('hidden');
    fileSelectedCard.classList.remove('hidden');
    btnDetectFile.classList.remove('hidden');
  }

  btnClearFile.addEventListener('click', (e) => {
    e.stopPropagation();
    selectedFile = null;
    fileInput.value = '';
    dropzonePrompt.classList.remove('hidden');
    fileSelectedCard.classList.add('hidden');
    btnDetectFile.classList.add('hidden');
  });

  function writeString(view, offset, string) {
    for (let i = 0; i < string.length; i++) {
      view.setUint8(offset + i, string.charCodeAt(i));
    }
  }

  function audioBufferToWavBlob(audioBuffer, maxDurationSeconds = 24) {
    const srcRate = audioBuffer.sampleRate;
    const targetRate = srcRate > 44100 ? 44100 : srcRate;
    const step = srcRate / targetRate;
    const numChannels = audioBuffer.numberOfChannels;
    const duration = Math.min(audioBuffer.duration, maxDurationSeconds);
    const numFrames = Math.floor(duration * targetRate);

    const monoData = new Float32Array(numFrames);
    const ch0 = audioBuffer.getChannelData(0);
    const ch1 = numChannels > 1 ? audioBuffer.getChannelData(1) : null;

    for (let i = 0; i < numFrames; i++) {
      const srcIdx = Math.min(ch0.length - 1, Math.floor(i * step));
      monoData[i] = ch1 ? (ch0[srcIdx] + ch1[srcIdx]) * 0.5 : ch0[srcIdx];
    }

    const byteRate = targetRate * 2;
    const dataSize = numFrames * 2;
    const buffer = new ArrayBuffer(44 + dataSize);
    const view = new DataView(buffer);

    writeString(view, 0, 'RIFF');
    view.setUint32(4, 36 + dataSize, true);
    writeString(view, 8, 'WAVE');
    writeString(view, 12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, byteRate, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(view, 36, 'data');
    view.setUint32(40, dataSize, true);

    let offset = 44;
    for (let i = 0; i < numFrames; i++) {
      const s = Math.max(-1, Math.min(1, monoData[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
      offset += 2;
    }

    return new Blob([view], { type: 'audio/wav' });
  }

  async function extractAudioSnippetFromMedia(file, maxDuration = 24) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return null;

    let audioCtx = null;
    try {
      audioCtx = new AudioContextClass();
      const audioBuffer = await audioCtx.decodeAudioData(await file.arrayBuffer());
      const wavBlob = audioBufferToWavBlob(audioBuffer, maxDuration);
      const cleanName = (file.name || 'media_audio').replace(/\.[^/.]+$/, '') + '.wav';
      return new File([wavBlob], cleanName, { type: 'audio/wav' });
    } catch (err) {
      console.warn('Client-side audio demuxing fell back to raw upload:', err);
      return null;
    } finally {
      if (audioCtx) {
        try { await audioCtx.close(); } catch (_) {}
      }
    }
  }

  btnDetectFile.addEventListener('click', () => {
    const file = selectedFile;
    if (!file) return;
    runDetection('Preparing your file…', async signal => {
      let upload = file;
      const video = file.type.startsWith('video/') || /\.(mp4|mkv|mov|avi|webm|3gp|flv|m4v|wmv|ts|mts|m2ts)$/i.test(file.name);
      if (SonicAPI.cloud && (video || file.size > 4 * 1024 * 1024)) {
        setProgress('Extracting an audio clip on this device…');
        let clip;
        await loadAudioReader(signal);
        SonicAPI.checkCancelled(signal);
        if (window.sonicamAudioClip) {
          try { clip = await window.sonicamAudioClip(file, signal); }
          catch (_) { SonicAPI.checkCancelled(signal); }
        }
        // Avoid decoding long movies or truncated MP4 containers in Web Audio.
        if (!clip && file.size <= 10 * 1024 * 1024 && !signal.aborted) {
          clip = await extractAudioSnippetFromMedia(file, 24);
        }
        SonicAPI.checkCancelled(signal);
        if (clip && clip.size > 1000) upload = clip;
      }
      const body = new FormData();
      const ext = {
        'audio/mpeg': 'mp3', 'audio/mp4': 'm4a', 'audio/ogg': 'ogg', 'audio/aac': 'aac',
        'audio/x-wav': 'wav', 'audio/wav': 'wav', 'audio/webm': 'webm', 'audio/flac': 'flac',
        'video/mp4': 'mp4', 'video/webm': 'webm', 'video/quicktime': 'mov', 'video/3gpp': '3gp',
      }[upload.type];
      const name = ext && !/\.\w{2,5}$/.test(upload.name) ? 'media.' + ext : upload.name;
      body.append('file', upload, name);
      setProgress('Identifying music in ' + formatBytes(upload.size) + '…');
      const result = await SonicAPI.recognize('/api/recognize/file', { method: 'POST', body }, signal, upload.size);
      return { ...result, localAudio: upload, audioLabel: 'File audio' };
    });
  });

  // ==========================================
  // Live Microphone Capture
  // ==========================================
  function setBusy() {
    detectButtons.forEach(btn => { btn.disabled = Boolean(recording || activeJob); });
    btnRecordMic.disabled = Boolean(activeJob || (recording && !recording.started));
  }

  function releaseMic(session, message = 'Tap the microphone to listen') {
    clearInterval(session.timer);
    clearTimeout(session.permissionTimer);
    if (session.stream) session.stream.getTracks().forEach(track => track.stop());
    if (recording !== session) return;
    recording = null;
    visualizer.disconnectStream();
    visualizer.setMode('idle');
    btnRecordMic.classList.remove('recording');
    btnRecordMic.setAttribute('aria-label', 'Start listening');
    micRadarBox.classList.remove('recording');
    micTimer.classList.add('hidden');
    micStatusText.textContent = message;
    setBusy();
  }

  function discardRecording() {
    const session = recording;
    if (!session) return;
    // A tab change, Back or switching apps must never submit a partial clip.
    releaseMic(session, 'Recording cancelled. Tap to try again.');
    if (session.recorder && session.recorder.state === 'recording') session.recorder.stop();
  }

  function finishRecording() {
    const session = recording;
    if (!session || !session.recorder || session.recorder.state !== 'recording') return;
    clearInterval(session.timer);
    btnRecordMic.disabled = true;
    session.submit = true;
    session.recorder.stop();
  }

  async function startMicRecording() {
    if (recording || activeJob) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      micStatusText.textContent = 'Recording needs HTTPS and a current WebView or browser. Try uploading a recording.';
      return;
    }
    pausePreview();
    const session = { chunks: [] };
    recording = session;
    micStatusText.textContent = 'Waiting for microphone access…';
    session.permissionTimer = setTimeout(() => {
      releaseMic(session, 'Microphone access timed out. Check permissions and tap to retry.');
    }, 60000);
    setBusy();
    try {
      // react-native-webview handles Android's permission request as part of
      // getUserMedia. A second, independent permission prompt races that one.
      session.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      clearTimeout(session.permissionTimer);
      if (recording !== session || document.hidden) {
        releaseMic(session);
        return;
      }
      const mimeType = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/aac']
        .find(type => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(type));
      const recorder = new MediaRecorder(session.stream, mimeType ? { mimeType } : {});
      session.recorder = recorder;
      recorder.ondataavailable = e => {
        if (e.data && e.data.size) session.chunks.push(e.data);
      };
      recorder.onerror = () => releaseMic(session, 'Recording failed. Tap the microphone to try again.');
      recorder.onstop = () => {
        if (recording !== session) return;
        if (!session.submit) return releaseMic(session, 'Recording interrupted. Tap to try again.');
        const blob = new Blob(session.chunks, { type: recorder.mimeType || mimeType || 'audio/webm' });
        if (blob.size < 500 || Date.now() - session.started < 2000) {
          return releaseMic(session, 'Too short. Record at least 2 seconds of music.');
        }
        releaseMic(session);
        runDetection('Checking the recording…', signal => {
          const body = new FormData();
          const ext = (blob.type.match(/mp4|ogg|wav|aac/i) || ['webm'])[0];
          body.append('audio_blob', blob, 'ambient_mic.' + ext);
          setProgress('Listening for a match…');
          return SonicAPI.recognize('/api/recognize/mic', { method: 'POST', body }, signal, blob.size)
            .then(result => ({ ...result, localAudio: blob, audioLabel: 'Your recording' }));
        });
      };
      recorder.start(500);
      session.started = Date.now();
      setBusy();
      visualizer.connectStream(session.stream);
      btnRecordMic.classList.add('recording');
      btnRecordMic.setAttribute('aria-label', 'Stop and identify song');
      micRadarBox.classList.add('recording');
      micStatusText.textContent = 'Listening… Tap again to identify early.';
      micTimer.classList.remove('hidden');
      micTimer.textContent = '00:15';
      session.timer = setInterval(() => {
        const left = Math.max(0, 15 - Math.floor((Date.now() - session.started) / 1000));
        micTimer.textContent = '00:' + String(left).padStart(2, '0');
        if (!left) finishRecording();
      }, 250);
    } catch (error) {
      releaseMic(session, error.name === 'NotAllowedError'
        ? 'Microphone blocked. Allow microphone access in settings, then tap again.'
        : 'Can’t start recording. Close other apps using the microphone or upload a recording.');
    }
  }

  btnRecordMic.addEventListener('click', () => recording ? finishRecording() : startMicRecording());

  function onBackground() {
    pausePreview();
    // Android may pause the WebView while showing the OS permission dialog.
    // No audio is captured yet. A late grant is also checked against
    // document.hidden before starting the recorder.
    if (recording && recording.started) discardRecording();
  }

  document.addEventListener('visibilitychange', () => { if (document.hidden) onBackground(); });
  window.addEventListener('pagehide', () => {
    pausePreview();
    discardRecording();
  });
  window.addEventListener('sonicam-background', onBackground);

  async function runDetection(message, task) {
    if (activeJob || recording) return;
    const job = new AbortController();
    activeJob = job;
    setBusy();
    startPipeline(message);
    try {
      const data = await task(job.signal);
      if (activeJob === job) renderResult(data);
    } catch (err) {
      if (activeJob === job) renderError(err.message);
    } finally {
      if (activeJob === job) stopPipeline();
    }
  }

  function cancelDetection() {
    if (!activeJob) return;
    activeJob.abort();
    stopPipeline();
    if (systemBadge.classList.contains('is-checking')) SonicAPI.refresh();
    showToast('Detection cancelled');
  }

  // ==========================================
  // Recognition progress
  // ==========================================
  function startPipeline(initialMsg) {
    clearPreview();

    pipelineSection.classList.remove('hidden');
    resultSection.classList.add('hidden');
    notFoundSection.classList.add('hidden');
    visualizer.setMode('analyzing');

    pipelineSection.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

    setProgress(initialMsg);
    pipelineStartTime = Date.now();
    pipelineElapsed.textContent = '0.0s';

    clearInterval(pipelineTimerInterval);
    pipelineTimerInterval = setInterval(() => {
      const sec = ((Date.now() - pipelineStartTime) / 1000).toFixed(1);
      pipelineElapsed.textContent = `${sec}s`;
    }, 100);
  }

  function setProgress(message) {
    pipelineHeading.textContent = message;
    const stage = /catalog|title/i.test(message) ? 4 : /identifying|listening/i.test(message) ? 3 :
      /extracting|checking the post/i.test(message) ? 2 : 1;
    document.querySelectorAll('.pipeline-steps .step-card').forEach((step, index) => {
      step.classList.toggle('active', index + 1 === stage);
      step.classList.toggle('completed', index + 1 < stage);
    });
  }

  function stopPipeline() {
    activeJob = null;
    setBusy();
    clearInterval(pipelineTimerInterval);
    pipelineSection.classList.add('hidden');
    if (visualizer.mode === 'analyzing') visualizer.setMode('idle');
  }

  btnCancelPipeline.addEventListener('click', cancelDetection);

  // ==========================================
  // Render Result Showcase
  // ==========================================
  function formatMatchSourceLabel(source) {
    if (source === 'acoustic_fingerprint') return { text: 'ACOUSTIC FINGERPRINT', cls: 'is-acoustic' };
    if (source === 'content_id') return { text: 'CONTENT ID TAG', cls: 'is-catalog' };
    if (source === 'catalog_lookup') return { text: 'CATALOG MATCH', cls: 'is-catalog' };
    return null;
  }

  function renderResult(data, options = {}) {
    const { preserveHistoryOrder = false } = options;

    if (!data || data.success === false) {
      renderError(data && (data.message || data.error));
      return;
    }
    if (!data.matched || !data.song) {
      renderNotFound(data);
      return;
    }

    const song = data.song;
    // Earlier servers sometimes fingerprinted a catalog preview of the suggested
    // track. That does not establish that the original video contains this song.
    const fromPreview = data.source_info && data.source_info.fallback_song;
    const matchSource = fromPreview ? 'catalog_lookup' : (data.match_source || song.match_source);

    document.getElementById('matchStatusText').textContent =
      matchSource === 'acoustic_fingerprint' ? 'Audio match' : 'Suggested song';

    const fallbackArt = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 200 200'><rect width='200' height='200' fill='%231a120c'/><text x='50%' y='50%' font-size='64' text-anchor='middle' dominant-baseline='middle' fill='%23e5a950'>🎵</text></svg>";
    albumCoverImg.src = song.cover_art || fallbackArt;
    albumCoverImg.onerror = () => { albumCoverImg.onerror = null; albumCoverImg.src = fallbackArt; };

    resultBackdropGlow.style.background = song.cover_art
      ? 'radial-gradient(circle, rgba(229, 169, 80, 0.28) 0%, transparent 70%)'
      : 'radial-gradient(circle, rgba(140, 74, 34, 0.25) 0%, transparent 70%)';

    genreBadge.textContent = song.genre || 'MUSIC';

    if (matchSourceBadge) {
      const badgeInfo = formatMatchSourceLabel(matchSource);
      if (badgeInfo) {
        matchSourceBadge.textContent = badgeInfo.text;
        matchSourceBadge.className = `match-source-pill ${badgeInfo.cls}`;
      } else {
        matchSourceBadge.classList.add('hidden');
      }
    }

    songTitle.textContent = song.title;
    songArtist.textContent = song.artist;
    songAlbum.textContent = song.album || 'Unknown Album';

    if (song.release_year) {
      songYear.textContent = song.release_year;
      pillRelease.classList.remove('hidden');
    } else {
      pillRelease.classList.add('hidden');
    }

    if (song.label && song.label !== 'Unknown Label') {
      songLabel.textContent = song.label;
      pillLabel.classList.remove('hidden');
    } else {
      pillLabel.classList.add('hidden');
    }

    if (song.offset_seconds !== null && song.offset_seconds !== undefined && !Number.isNaN(Number(song.offset_seconds))) {
      matchOffsetTag.textContent = `• MATCHED AT ${formatTime(Number(song.offset_seconds))}`;
    } else {
      matchOffsetTag.textContent = '';
    }

    setupPreview(song, data);

    const links = song.links || {};
    const qEnc = encodeURIComponent(`${song.title} ${song.artist}`);
    linkSpotify.href = links.spotify || `https://open.spotify.com/search/${qEnc}`;
    linkApple.href = links.apple_music || `https://music.apple.com/us/search?term=${qEnc}`;
    linkYtMusic.href = links.youtube_music || `https://music.youtube.com/search?q=${qEnc}`;
    if (links.shazam) {
      linkShazam.href = links.shazam;
      linkShazam.classList.remove('hidden');
    } else {
      linkShazam.classList.add('hidden');
    }

    if (Array.isArray(song.lyrics) && song.lyrics.length > 0) {
      lyricsAccordion.classList.remove('hidden');
      lyricsText.textContent = song.lyrics.join('\n');
      lyricsContent.classList.add('hidden');
      lyricsAccordion.classList.remove('open');
    } else {
      lyricsAccordion.classList.add('hidden');
    }

    resultSection.classList.remove('hidden');
    notFoundSection.classList.add('hidden');
    resultSection.scrollIntoView({ behavior: 'smooth', block: 'start' });

    if (navigator.vibrate) {
      try { navigator.vibrate([40, 50, 40]); } catch (_) {}
    }

    if (!preserveHistoryOrder) {
      saveToHistory({ ...song, match_source: matchSource });
    }
  }

  // Some links only expose a title. A catalog suggestion is never an audio match.
  async function lookupYouTube(id, signal) {
    const canonical = encodeURIComponent('https://www.youtube.com/watch?v=' + id);
    for (const endpoint of ['https://www.youtube.com/oembed?format=json&url=', 'https://noembed.com/embed?url=']) {
      try {
        const info = await SonicAPI.requestJSON(endpoint + canonical, {}, signal, 5000);
        if (!info.title || /#shorts\b/i.test(info.title)) continue;
        const title = info.title.replace(/#\S+|\[.*?\]|\(.*?\)/g, '')
          .replace(/\b(official|music video|lyrics?|video|audio|shorts|4k|hd)\b/gi, '').trim();
        if (title.length < 2) return null;
        return await lookupCatalog(title, signal);
      } catch (_) {
        SonicAPI.checkCancelled(signal);
      }
    }
    return null;
  }

  async function lookupCatalog(title, signal, fromCaption = false) {
    const url = 'https://itunes.apple.com/search?entity=song&limit=5&term=' + encodeURIComponent(title);
    const response = await SonicAPI.requestJSON(url, {}, signal);
    const tokens = text => String(text).normalize('NFC').toLowerCase().split(/[\s.,/()—&:|"-]+/).filter(Boolean);
    const terms = new Set(tokens(title));
    let best = null;
    let bestScore = 0;
    for (const item of response.results || []) {
      if (!item.trackName || !item.artistName) continue;
      const target = new Set(tokens(item.trackName + ' ' + item.artistName));
      const score = [...terms].filter(term => target.has(term)).length;
      if (fromCaption && (score < Math.ceil(terms.size * 0.8) ||
          !tokens(item.trackName).some(word => terms.has(word)))) continue;
      if (score >= Math.ceil(terms.size * 0.6) && score > bestScore) {
        bestScore = score;
        best = item;
      }
    }
    if (!best) return { matched: false, message: 'No matching release found. Try the song title and artist together.' };
    return {
      success: true, matched: true, match_source: 'catalog_lookup',
      song: {
        title: best.trackName, artist: best.artistName, album: best.collectionName,
        release_year: (best.releaseDate || '').slice(0, 4), genre: best.primaryGenreName,
        cover_art: (best.artworkUrl100 || '').replace('100x100bb', '600x600bb'),
        preview_url: best.previewUrl, links: { apple_music: best.trackViewUrl },
      },
    };
  }

  function renderNotFound(data) {
    clearPreview();

    document.querySelector('.notfound-title').textContent = data.failure ? 'Couldn’t finish' : 'No match found';
    notFoundSection.classList.remove('hidden');
    resultSection.classList.add('hidden');
    notFoundMessage.textContent =
      data.message ||
      "We analyzed the acoustic landmarks of this audio, but it didn't match any commercial music release in the global database.";

    const fallback = data.fallback_track;
    if (fallback && fallback.title) {
      activeFallbackHint = fallback;
      fallbackTitle.textContent = fallback.title;
      fallbackArtist.textContent = fallback.artist || 'Unknown Artist';
      fallbackBox.classList.remove('hidden');
    } else {
      activeFallbackHint = null;
      fallbackBox.classList.add('hidden');
    }

    notFoundSection.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  btnSearchFallbackHint.addEventListener('click', () => {
    if (!activeFallbackHint) return;
    const { title, artist } = activeFallbackHint;
    const query = artist && !/^(Unknown|Unknown Artist|Detected Video Text)$/i.test(artist)
      ? title + ' ' + artist : title;
    runDetection('Searching the catalog…', signal => lookupCatalog(query, signal));
  });

  function renderError(message) {
    renderNotFound({
      failure: true, matched: false,
      message: String(message || 'Something went wrong. Please try again.'),
    });
  }

  // ==========================================
  // Audio Preview Player Controls
  // ==========================================
  // A playback session belongs to exactly one result, including when the
  // user opens History while a catalog request is still pending.
  const previewLabel = document.getElementById('previewLabel');
  let player = null;

  function showPlayState(playing) {
    playIcon.classList.toggle('hidden', playing);
    pauseIcon.classList.toggle('hidden', !playing);
    btnPlayPreview.title = playing ? 'Pause audio' : 'Play audio';
    btnPlayPreview.setAttribute('aria-label', btnPlayPreview.title);
    coverArtContainer.classList.toggle('playing', playing && !audioPreviewElement.paused);
  }

  function pausePreview() {
    if (player) player.requested = false;
    audioPreviewElement.pause();
    showPlayState(false);
  }

  function clearPreview() {
    pausePreview();
    if (player) {
      player.controller.abort();
      if (player.blobUrl) URL.revokeObjectURL(player.blobUrl);
    }
    player = null;
    audioPreviewElement.removeAttribute('src');
    audioPreviewElement.load();
    resetPlayerUI();
  }

  function setupPreview(song, data) {
    clearPreview();
    audioPreviewElement.loop = false;
    if (btnLoopAudio) btnLoopAudio.classList.remove('active');
    previewPlayerBox.classList.remove('hidden');
    const session = player = {
      song, controller: new AbortController(), queue: [], tried: new Set(),
      requested: false, loading: false, searched: false,
    };
    if (typeof song.preview_url === 'string' && /^https:\/\//i.test(song.preview_url)) {
      session.queue.push({ url: song.preview_url, label: 'Song preview' });
    }
    if (data.match_source === 'acoustic_fingerprint') {
      // Only local objects or a size-bounded MP3 can become source audio.
      // Never put recordings, signed video URLs or blob URLs in History.
      if (data.localAudio instanceof Blob) {
        session.blobUrl = URL.createObjectURL(data.localAudio);
        session.queue.push({ url: session.blobUrl, label: data.audioLabel });
      } else if (typeof data.source_clip === 'string' && data.source_clip.length <= 540000 &&
                 /^[A-Za-z0-9+/]+={0,2}$/.test(data.source_clip)) {
        session.queue.push({ url: 'data:audio/mpeg;base64,' + data.source_clip, label: 'Reel audio' });
      }
    }
    nextPreview(session);
  }

  async function nextPreview(session) {
    if (player !== session || session.loading) return;
    if (!session.queue.length && !session.searched) {
      session.loading = session.searched = true;
      previewLabel.textContent = 'Finding preview…';
      try {
        const streams = await SonicAPI.previews(session.song, session.controller.signal);
        for (const url of streams) {
          if (typeof url === 'string' && /^https:\/\//i.test(url) && !session.tried.has(url)) {
            session.queue.push({ url, label: 'Song preview' });
          }
        }
      } catch (_) { /* Links to music services remain available. */ }
      if (player !== session) return;
      session.loading = false;
    }
    const source = session.queue.shift();
    if (!source) {
      if (session.requested) showToast('No playable preview. Try a music service below.');
      pausePreview();
      previewLabel.textContent = 'Retry preview';
      audioPreviewElement.removeAttribute('src');
      audioPreviewElement.load();
      return;
    }
    session.tried.add(source.url);
    previewLabel.textContent = source.label;
    resetPlayerUI();
    audioPreviewElement.preload = source.label === 'Song preview' ? 'none' : 'metadata';
    audioPreviewElement.src = source.url;
    audioPreviewElement.load();
    if (session.requested) playPreview(session);
  }

  function playPreview(session) {
    if (recording || activeJob || document.hidden || player !== session) return pausePreview();
    const url = audioPreviewElement.src;
    showPlayState(true);
    audioPreviewElement.play().catch(err => {
      if (player !== session || !session.requested || audioPreviewElement.src !== url ||
          audioPreviewElement.error || err.name === 'AbortError') return;
      pausePreview();
      showToast('Tap Play again to start audio.');
    });
  }

  btnPlayPreview.addEventListener('click', () => {
    if (!player || recording || activeJob) return;
    if (player.requested || !audioPreviewElement.paused) return pausePreview();
    player.requested = true;
    showPlayState(true);
    if (player.loading) return;
    if (audioPreviewElement.getAttribute('src') && !audioPreviewElement.error) return playPreview(player);
    player.searched = false;
    player.tried.clear();
    nextPreview(player);
  });

  audioPreviewElement.addEventListener('play', () => {
    if (!player || document.hidden || recording || activeJob) return pausePreview();
    player.requested = true;
    showPlayState(true);
    visualizer.setMode('playback-sim');
  });

  audioPreviewElement.addEventListener('pause', () => {
    if (!audioPreviewElement.paused) return;
    if (player && !audioPreviewElement.error && !player.loading) player.requested = false;
    showPlayState(false);
    if (visualizer.mode === 'playback-sim' || visualizer.mode === 'playback') visualizer.setMode('idle');
  });

  function updateTimeline() {
    const cur = audioPreviewElement.currentTime || 0;
    const dur = audioPreviewElement.duration;
    if (!Number.isFinite(dur) || !dur) return;
    progressBarFill.style.width = Math.min(100, Math.max(0, cur / dur * 100)) + '%';
    playerCurrentTime.textContent = formatTime(cur) + ' / ' + formatTime(dur);
  }

  audioPreviewElement.addEventListener('timeupdate', updateTimeline);
  audioPreviewElement.addEventListener('durationchange', updateTimeline);
  audioPreviewElement.addEventListener('ended', () => {
    if (!audioPreviewElement.ended) return;
    pausePreview();
    resetPlayerUI();
    visualizer.setMode('idle');
  });

  audioPreviewElement.addEventListener('error', () => {
    if (!player || !audioPreviewElement.error || !audioPreviewElement.getAttribute('src')) return;
    if (!activeJob && !recording) visualizer.setMode('idle');
    nextPreview(player);
  });

  progressBarContainer.addEventListener('click', (e) => {
    const rect = progressBarContainer.getBoundingClientRect();
    if (!rect.width) return;
    const pct = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    if (audioPreviewElement.duration && Number.isFinite(audioPreviewElement.duration)) {
      audioPreviewElement.currentTime = pct * audioPreviewElement.duration;
    }
  });

  btnMute.addEventListener('click', () => {
    audioPreviewElement.muted = !audioPreviewElement.muted;
    btnMute.style.opacity = audioPreviewElement.muted ? '0.4' : '1';
  });

  if (btnLoopAudio) {
    btnLoopAudio.addEventListener('click', () => {
      audioPreviewElement.loop = !audioPreviewElement.loop;
      btnLoopAudio.classList.toggle('active', audioPreviewElement.loop);
      showToast(audioPreviewElement.loop ? '🔁 Loop on' : '➡️ Loop off');
    });
  }

  function resetPlayerUI() {
    playIcon.classList.remove('hidden');
    pauseIcon.classList.add('hidden');
    progressBarFill.style.width = '0%';
    playerCurrentTime.textContent = '0:00 / ' + (audioPreviewElement.ended && Number.isFinite(audioPreviewElement.duration) ? formatTime(audioPreviewElement.duration) : '--:--');
  }

  // ==========================================
  // Copy, Share & Navigation Handlers
  // ==========================================
  btnCopySongTitle.addEventListener('click', async () => {
    const textToCopy = `${songTitle.textContent} - ${songArtist.textContent}`;
    const ok = await copyTextToClipboard(textToCopy);
    if (ok) {
      copyTooltip.classList.add('show');
      setTimeout(() => copyTooltip.classList.remove('show'), 1800);
    }
  });

  btnToggleLyrics.addEventListener('click', () => {
    const isClosed = lyricsContent.classList.contains('hidden');
    lyricsContent.classList.toggle('hidden', !isClosed);
    lyricsAccordion.classList.toggle('open', isClosed);
  });

  btnCopyLyrics.addEventListener('click', async () => {
    if (!lyricsText.textContent) return;
    const ok = await copyTextToClipboard(lyricsText.textContent);
    if (ok) {
      btnCopyLyrics.querySelector('span').textContent = 'Lyrics Copied!';
      showToast('✓ Lyrics copied to clipboard!');
      setTimeout(() => {
        btnCopyLyrics.querySelector('span').textContent = 'Copy Full Lyrics';
      }, 2000);
    }
  });

  window.addEventListener('online', SonicAPI.refresh);
  window.addEventListener('offline', SonicAPI.refresh);

  btnIdentifyAnother.addEventListener('click', () => {
    clearPreview();
    visualizer.setMode('idle');
    resultSection.classList.add('hidden');
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (document.getElementById('tabLink').classList.contains('active')) urlInput.focus();
  });

  if (btnShareSong) {
    btnShareSong.addEventListener('click', async () => {
      const title = songTitle.textContent;
      const artist = songArtist.textContent;
      const link =
        (linkSpotify && !linkSpotify.classList.contains('hidden') ? linkSpotify.href : null) ||
        (linkYtMusic && !linkYtMusic.classList.contains('hidden') ? linkYtMusic.href : null) ||
        window.location.href;
      const shareData = {
        title: `${title} - ${artist}`,
        text: `🎵 Identified with SonicAM: "${title}" by ${artist}\nListen here:`,
        url: link,
      };

      if (sendNative({ type: 'SHARE', message: shareData.text + ' ' + link })) return;
      if (navigator.share) {
        try {
          await navigator.share(shareData);
          return;
        } catch (e) {
          if (e.name === 'AbortError') return;
        }
      }

      const copied = await copyTextToClipboard(`🎵 "${title}" by ${artist} — ${link}`);
      showToast(copied ? '✓ Track details copied to clipboard!' : `"${title}" by ${artist}`);
    });
  }

  btnRetryNotFound.addEventListener('click', () => {
    notFoundSection.classList.add('hidden');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });

  if (btnSwitchToFile) {
    btnSwitchToFile.addEventListener('click', () => {
      notFoundSection.classList.add('hidden');
      const fileTab = document.getElementById('tabFileBtn');
      if (fileTab) fileTab.click();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  if (btnSwitchToMic) {
    btnSwitchToMic.addEventListener('click', () => {
      notFoundSection.classList.add('hidden');
      const micTab = document.getElementById('tabMicBtn');
      if (micTab) micTab.click();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  // ==========================================
  // Detection History (Safe LocalStorage & Safe DOM)
  // ==========================================
  function saveToHistory(song) {
    historyItems = historyItems.filter(item => !(item.title === song.title && item.artist === song.artist));
    historyItems.unshift({
      offset_seconds: song.offset_seconds,
      lyrics: Array.isArray(song.lyrics) ? song.lyrics.slice(0, 300) : [],
      title: song.title,
      artist: song.artist,
      album: song.album,
      cover_art: song.cover_art,
      preview_url: song.preview_url,
      genre: song.genre,
      release_year: song.release_year,
      label: song.label,
      match_source: song.match_source,
      links: song.links,
      timestamp: Date.now(),
    });

    if (historyItems.length > 25) historyItems.pop();
    persistHistoryToStorage();
    updateHistoryUI();
  }

  function updateHistoryUI() {
    historyCounter.textContent = String(historyItems.length);
    historyCounter.classList.toggle('hidden', historyItems.length === 0);

    if (historySearchWrap) {
      historySearchWrap.classList.toggle('hidden', historyItems.length === 0);
    }

    const query = historySearchInput ? historySearchInput.value.trim().toLowerCase() : '';
    const filtered = query
      ? historyItems.filter(
          item =>
            (item.title || '').toLowerCase().includes(query) ||
            (item.artist || '').toLowerCase().includes(query)
        )
      : historyItems;

    historyList.querySelectorAll('.history-item').forEach(c => c.remove());

    if (filtered.length === 0) {
      historyEmpty.classList.remove('hidden');
      historyEmpty.querySelector('p').textContent =
        historyItems.length === 0
          ? 'No tracks identified yet in this session.'
          : 'No saved tracks match your filter.';
      return;
    }

    historyEmpty.classList.add('hidden');

    const fallbackThumb = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40'><rect width='40' height='40' fill='%231a120c'/><text x='50%' y='54%' font-size='18' text-anchor='middle' dominant-baseline='middle' fill='%23e5a950'>♪</text></svg>";

    filtered.forEach(item => {
      const card = document.createElement('div');
      card.className = 'history-item';

      const img = document.createElement('img');
      img.className = 'history-thumb';
      img.alt = 'art';
      img.src = item.cover_art || fallbackThumb;
      img.onerror = () => { img.onerror = null; img.src = fallbackThumb; };

      const details = document.createElement('div');
      details.className = 'history-details';

      const titleEl = document.createElement('div');
      titleEl.className = 'history-song-title';
      titleEl.textContent = item.title || 'Unknown Title';

      const artistEl = document.createElement('div');
      artistEl.className = 'history-artist';
      artistEl.textContent = item.artist || 'Unknown Artist';

      const timeEl = document.createElement('div');
      timeEl.className = 'history-time';
      timeEl.textContent = timeAgo(item.timestamp);

      details.appendChild(titleEl);
      details.appendChild(artistEl);
      details.appendChild(timeEl);

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'history-delete-btn';
      delBtn.title = 'Remove from history';
      delBtn.setAttribute('aria-label', 'Remove from history');
      delBtn.textContent = '×';
      delBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        historyItems = historyItems.filter(h => h !== item);
        persistHistoryToStorage();
        updateHistoryUI();
      });

      card.appendChild(img);
      card.appendChild(details);
      card.appendChild(delBtn);

      card.addEventListener('click', () => {
        renderResult({ matched: true, match_source: item.match_source, song: item }, { preserveHistoryOrder: true });
        closeHistoryDrawer();
      });

      historyList.appendChild(card);
    });
  }

  if (historySearchInput) {
    historySearchInput.addEventListener('input', updateHistoryUI);
  }

  if (btnExportHistory) {
    btnExportHistory.addEventListener('click', async () => {
      if (!historyItems || historyItems.length === 0) {
        showToast('No history items to export yet!');
        return;
      }

      let text = `🎵 SonicAM Identified Songs (${historyItems.length} tracks):\n\n`;
      historyItems.forEach((s, idx) => {
        text += `${idx + 1}. ${s.title} — ${s.artist} (${s.album || 'Single'})\n`;
      });

      const ok = await copyTextToClipboard(text);
      showToast(ok ? `✓ Copied ${historyItems.length} tracks playlist to clipboard!` : `History has ${historyItems.length} songs`);
    });
  }

  btnOpenHistory.addEventListener('click', () => {
    if (activeJob) return showToast('Cancel the current search to open history.');
    discardRecording();
    historyDrawer.classList.remove('hidden');
    drawerBackdrop.classList.remove('hidden');
  });

  btnCloseHistory.addEventListener('click', closeHistoryDrawer);
  drawerBackdrop.addEventListener('click', closeHistoryDrawer);

  function closeHistoryDrawer() {
    historyDrawer.classList.add('hidden');
    drawerBackdrop.classList.add('hidden');
  }

  btnClearHistory.addEventListener('click', () => {
    historyItems = [];
    if (historySearchInput) historySearchInput.value = '';
    try {
      localStorage.removeItem('sonic_history');
    } catch (_) {}
    updateHistoryUI();
    showToast('History cleared');
  });

  window.sonicamBack = () => {
    if (!historyDrawer.classList.contains('hidden')) closeHistoryDrawer();
    else if (recording) discardRecording();
    else if (activeJob) cancelDetection();
    else if (!resultSection.classList.contains('hidden')) btnIdentifyAnother.click();
    else if (!notFoundSection.classList.contains('hidden')) btnRetryNotFound.click();
    else if (platformHubCard.classList.contains('open')) btnTogglePlatforms.click();
    else if (!document.getElementById('tabLink').classList.contains('active')) document.getElementById('tabLinkBtn').click();
    else return false;
    return true;
  };

  // Keyboard shortcuts (Esc closes drawer, Ctrl/Cmd+K focuses URL input)
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !historyDrawer.classList.contains('hidden')) {
      closeHistoryDrawer();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      const linkTab = document.getElementById('tabLinkBtn');
      if (linkTab) linkTab.click();
      if (urlInput) {
        urlInput.focus();
        urlInput.select();
      }
    }
  });

  // ==========================================
  // Utilities
  // ==========================================
  function formatBytes(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  }

  function formatTime(seconds) {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs < 10 ? '0' : ''}${secs}`;
  }

  function timeAgo(timestamp) {
    const seconds = Math.floor((Date.now() - timestamp) / 1000);
    if (seconds < 60) return 'Just now';
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  }
});
