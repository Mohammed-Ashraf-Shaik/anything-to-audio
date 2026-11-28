/**
 * SonicAM Application Logic, Smart Backend Router & API Orchestration
 */

document.addEventListener('DOMContentLoaded', () => {
  // 24/7 Global Cloud Recognition Engines (Hugging Face Space + Vercel Failover)
  const HUGGINGFACE_BACKEND_URL = 'https://mohammed-ashraf-shaik-sonicam.hf.space';
  const VERCEL_BACKEND_URL = 'https://anything-to-audio-am.vercel.app';
  const REQUEST_TIMEOUT_MS = 70000;

  let activeBackend = window.SONICAM_BACKEND_URL || '';
  let backendMode = window.SONICAM_BACKEND_URL ? 'mobile-cloud' : 'detecting';
  let activeAbortController = null;
  let userCancelledRequest = false;

  const systemBadge = document.getElementById('systemBadge');
  const statusText = document.getElementById('statusText');
  const pipelineEngineTag = document.getElementById('pipelineEngineTag');

  function updateSystemStatusUI(state, label) {
    if (statusText && label) statusText.textContent = label;
    if (systemBadge) {
      systemBadge.classList.remove('is-checking', 'is-offline');
      if (state === 'checking') systemBadge.classList.add('is-checking');
      else if (state === 'offline') systemBadge.classList.add('is-offline');
    }
    if (pipelineEngineTag) {
      if (backendMode === 'same-origin') {
        const isLocal = /^(localhost|127\.0\.0\.1|0\.0\.0\.0)$/i.test(window.location.hostname);
        pipelineEngineTag.textContent = isLocal ? 'Local Engine' : 'Origin Engine';
      } else if (activeBackend === HUGGINGFACE_BACKEND_URL) {
        pipelineEngineTag.textContent = 'HF Docker Cloud';
      } else {
        pipelineEngineTag.textContent = 'Vercel Cloud';
      }
    }
  }

  function getApiUrl(endpoint) {
    if (activeBackend) {
      return activeBackend.replace(/\/+$/, '') + endpoint;
    }
    return endpoint;
  }

  async function probeBackendHealth(baseUrl, timeoutMs = 2500) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const target = (baseUrl ? baseUrl.replace(/\/+$/, '') : '') + '/api/health';
      const res = await fetch(target, { signal: controller.signal });
      if (!res.ok) return false;
      const data = await res.json().catch(() => null);
      return Boolean(data && data.status === 'healthy');
    } catch (_) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  // Initialize Backend Router: Prefer same-origin server when hosted over HTTP(S), else Cloud Pool
  (async function initBackendRouter() {
    if (!navigator.onLine) {
      updateSystemStatusUI('offline', 'Offline');
      return;
    }

    if (window.SONICAM_BACKEND_URL) {
      activeBackend = window.SONICAM_BACKEND_URL;
      backendMode = 'cloud';
      updateSystemStatusUI('ready', 'Cloud Ready');
      return;
    }

    const isHttpOrigin = window.location.protocol === 'http:' || window.location.protocol === 'https:';
    if (isHttpOrigin) {
      const sameOriginOk = await probeBackendHealth('', 2500);
      if (sameOriginOk) {
        activeBackend = '';
        backendMode = 'same-origin';
        const isLocal = /^(localhost|127\.0\.0\.1|0\.0\.0\.0)$/i.test(window.location.hostname);
        updateSystemStatusUI('ready', isLocal ? 'Local Engine Ready' : 'Engine Ready');
        return;
      }
    }

    // Fallback to cloud pool (check Vercel + HF in parallel, prefer healthy host)
    backendMode = 'cloud';
    const [hfOk, vercelOk] = await Promise.all([
      probeBackendHealth(HUGGINGFACE_BACKEND_URL, 2500),
      probeBackendHealth(VERCEL_BACKEND_URL, 3500),
    ]);

    if (hfOk) {
      activeBackend = HUGGINGFACE_BACKEND_URL;
      updateSystemStatusUI('ready', 'Cloud Ready (HF)');
    } else if (vercelOk) {
      activeBackend = VERCEL_BACKEND_URL;
      updateSystemStatusUI('ready', 'Cloud Ready');
    } else {
      activeBackend = VERCEL_BACKEND_URL;
      updateSystemStatusUI('offline', 'Server Unreachable');
    }
  })();

  // Resilient Fetch with Timeout, Cancellation, and Smart Multi-Cloud Failover
  async function fetchWithCloudFailover(endpoint, options = {}) {
    userCancelledRequest = false;
    activeAbortController = new AbortController();

    const executeFetch = async (baseUrl) => {
      const url = (baseUrl ? baseUrl.replace(/\/+$/, '') : '') + endpoint;
      const timeoutId = setTimeout(() => {
        if (activeAbortController) activeAbortController.abort('timeout');
      }, REQUEST_TIMEOUT_MS);

      try {
        return await fetch(url, {
          ...options,
          signal: activeAbortController.signal,
        });
      } finally {
        clearTimeout(timeoutId);
      }
    };

    const primaryBase = activeBackend;
    try {
      const res = await executeFetch(primaryBase);
      const shouldFailoverStatus =
        res.status === 502 ||
        res.status === 503 ||
        res.status === 504 ||
        res.status === 429 ||
        (res.status === 413 && primaryBase === VERCEL_BACKEND_URL);

      if (!shouldFailoverStatus || backendMode === 'same-origin') {
        return res;
      }
      throw new Error(`Backend status ${res.status}`);
    } catch (err) {
      if (userCancelledRequest || (err.name === 'AbortError' && activeAbortController?.signal?.reason !== 'timeout')) {
        throw new Error('Detection cancelled.');
      }

      if (backendMode === 'same-origin') {
        if (err.name === 'AbortError') {
          throw new Error('Request timed out while processing media. Please try a shorter clip.');
        }
        throw err;
      }

      const altBackend = primaryBase === HUGGINGFACE_BACKEND_URL ? VERCEL_BACKEND_URL : HUGGINGFACE_BACKEND_URL;
      console.warn(`Primary backend (${primaryBase || 'same-origin'}) failed (${err.message}), failing over to ${altBackend}`);

      // Recreate AbortController for clean failover attempt
      activeAbortController = new AbortController();
      const altRes = await executeFetch(altBackend);
      if (altRes.ok) {
        activeBackend = altBackend;
        updateSystemStatusUI('ready', altBackend === HUGGINGFACE_BACKEND_URL ? 'Cloud Ready (HF)' : 'Cloud Ready');
      }
      return altRes;
    } finally {
      activeAbortController = null;
    }
  }

  // Safe JSON/text error extraction
  async function extractHttpErrorMessage(response, fallbackMsg) {
    try {
      const data = await response.json();
      if (data && (data.detail || data.error || data.message)) {
        return data.detail || data.error || data.message;
      }
    } catch (_) {
      const text = await response.text().catch(() => '');
      if (text) return text.slice(0, 220);
    }
    return fallbackMsg;
  }

  // Strip APK/repo badges when running inside standalone Android WebView
  if (window.ReactNativeWebView || window.SONICAM_IS_MOBILE_APP || document.body.classList.contains('is-mobile-app')) {
    document.body.classList.add('is-mobile-app');
    document.querySelectorAll(
      '#btnDirectDownloadApk, .hero-apk-badge-wrapper, .hero-apk-badge, a[href*="SonicAM"], a[href*=".apk"], a[href*="github.com"], a[href*="huggingface.co"], .footer-links, .dev-link'
    ).forEach(el => el.remove());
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
  const stepCards = [
    document.getElementById('step1'),
    document.getElementById('step2'),
    document.getElementById('step3'),
    document.getElementById('step4'),
  ];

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
  let mediaRecorder = null;
  let recordedChunks = [];
  let isRecording = false;
  let isStartingMic = false;
  let micTimerInterval = null;
  let micStream = null;
  let activeFallbackHint = null;
  let historyItems = loadHistoryFromStorage();

  function loadHistoryFromStorage() {
    try {
      const parsed = JSON.parse(localStorage.getItem('sonic_history') || '[]');
      return Array.isArray(parsed) ? parsed : [];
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

      if (isRecording) stopMicRecording();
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

  function detectPlatformFromInput(val) {
    if (!val || val.trim().length < 2) return null;
    const clean = val.trim();
    for (const p of PLATFORMS_MAP) {
      if (p.match.test(clean)) return { ...p, isSearch: false };
    }
    if (/^https?:\/\//i.test(clean) || /^(?:www\.|(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?:\/.*)?$)/i.test(clean)) {
      return { name: 'Website / HTML5 Media Link', domain: 'web', isSearch: false };
    }
    return { name: 'Song / Artist Query', domain: null, isSearch: true };
  }

  function updatePlatformDetectionUI() {
    const val = urlInput ? urlInput.value : '';
    if (btnClearUrl) {
      btnClearUrl.classList.toggle('hidden', val.trim().length === 0);
    }

    const plat = detectPlatformFromInput(val);
    platChips.forEach(c => c.classList.remove('active-detected'));

    if (plat && platformDetectedPill && detectedPlatformName && detectedPlatformStatus) {
      if (plat.isSearch) {
        platformDetectedPill.classList.add('is-search-mode');
        detectedPlatformName.textContent = `Catalog Search Mode: "${val.trim().slice(0, 36)}"`;
        detectedPlatformStatus.textContent = 'Direct Lookup';
      } else {
        platformDetectedPill.classList.remove('is-search-mode');
        detectedPlatformName.textContent = `Detected: ${plat.name}`;
        detectedPlatformStatus.textContent = 'Supported ✓';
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

  if (btnPasteUrl) {
    btnPasteUrl.addEventListener('click', async () => {
      try {
        if (!navigator.clipboard || !navigator.clipboard.readText) {
          throw new Error('Clipboard API unavailable');
        }
        const text = await navigator.clipboard.readText();
        if (text && text.trim()) {
          urlInput.value = text.trim();
          updatePlatformDetectionUI();
          showToast('Pasted! Identifying song...');
          submitUrlRecognition();
        } else {
          showToast('Clipboard is empty');
        }
      } catch (err) {
        console.warn('Could not read clipboard:', err);
        showToast('Tip: Tap & paste link into the box');
        urlInput.focus();
      }
    });
  }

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

  async function submitUrlRecognition() {
    const raw = urlInput.value.trim();
    if (!raw) {
      showToast('Paste a link or enter a song title first');
      urlInput.focus();
      return;
    }

    const match = raw.match(/https?:\/\/[^\s<>"')\]]+/i);
    let url = match ? match[0].replace(/[.,;:]+$/, '') : raw;

    if (!url.startsWith('http://') && !url.startsWith('https://')) {
      if (/^(?:www\.|(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?:\/.*)?$)/i.test(url)) {
        url = 'https://' + url;
      }
    }
    urlInput.value = url;
    updatePlatformDetectionUI();

    // Direct Song Title / Artist Search Query (non-URL)
    if (!url.startsWith('http://') && !url.startsWith('https://')) {
      startPipeline('Searching global music catalog...');
      advancePipelineStep(1, 'Matching track titles and artists...');
      try {
        const response = await fetchWithCloudFailover('/api/recognize/url', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: raw }),
        });
        advancePipelineStep(3, 'Formatting song metadata...');
        if (!response.ok) {
          const msg = await extractHttpErrorMessage(response, `Catalog search returned ${response.status}.`);
          throw new Error(msg);
        }
        const data = await response.json();
        stopPipeline();
        renderResult(data);
      } catch (err) {
        if (err.message === 'Detection cancelled.') return;
        try {
          await resolveAndRenderFallbackSong({ title: raw });
          stopPipeline();
        } catch (fbErr) {
          stopPipeline();
          renderError(fbErr.message);
        }
      }
      return;
    }

    startPipeline('Opening link & analyzing audio...');
    advancePipelineStep(0, 'Opening media link & checking stream...');

    try {
      advancePipelineStep(1, 'Extracting 44.1kHz audio snippet...');

      const response = await fetchWithCloudFailover('/api/recognize/url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      });

      advancePipelineStep(2, 'Scanning acoustic landmark fingerprints...');

      if (!response.ok) {
        const msg = await extractHttpErrorMessage(response, `Server returned status ${response.status} while analyzing link.`);
        throw new Error(msg);
      }

      advancePipelineStep(3, 'Delivering song result...');
      const data = await response.json();

      stopPipeline();
      renderResult(data);
    } catch (err) {
      if (err.message === 'Detection cancelled.') return;
      console.warn('Backend link analysis note:', err.message);
      const isYouTube = /youtube\.com|youtu\.be/i.test(url);
      if (isYouTube && /youtube|bot|restricted|422|503|failed to fetch/i.test(err.message)) {
        advancePipelineStep(2, 'Resolving YouTube video via client network fallback...');
        try {
          const clientData = await resolveYouTubeInBrowser(url);
          if (clientData) {
            advancePipelineStep(3, 'Delivering song result...');
            stopPipeline();
            renderResult(clientData);
            return;
          }
        } catch (clientErr) {
          console.warn('Client fallback failed:', clientErr);
        }
      }
      stopPipeline();
      renderError(err.message);
    }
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

  dropzone.addEventListener('click', () => {
    if (!selectedFile) fileInput.click();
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
      const sliceBuffer = await file.slice(0, Math.min(file.size, 50 * 1024 * 1024)).arrayBuffer();
      const audioBuffer = await audioCtx.decodeAudioData(sliceBuffer);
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

  btnDetectFile.addEventListener('click', async () => {
    if (!selectedFile) return;

    startPipeline('Analyzing and preparing media file...');
    advancePipelineStep(0);

    let fileToUpload = selectedFile;
    const ext = selectedFile.name.includes('.') ? selectedFile.name.split('.').pop().toLowerCase() : '';
    const isVideo = (selectedFile.type && selectedFile.type.startsWith('video/')) ||
      ['mp4', 'mov', 'webm', 'mkv', 'avi', 'flv', 'wmv', 'm4v', '3gp', 'ts'].includes(ext);

    // Only pre-extract in browser when targeting serverless cloud limits or large video containers
    if (backendMode !== 'same-origin' && (isVideo || selectedFile.size > 4 * 1024 * 1024)) {
      advancePipelineStep(0, 'Demuxing compact audio snippet in browser...');
      try {
        const extractedAudio = await extractAudioSnippetFromMedia(selectedFile, 24);
        if (extractedAudio && extractedAudio.size > 1000 && extractedAudio.size < 4.2 * 1024 * 1024) {
          fileToUpload = extractedAudio;
        }
      } catch (e) {
        console.warn('Client-side video demuxer skipped:', e);
      }
    }

    const formData = new FormData();
    formData.append('file', fileToUpload);

    try {
      advancePipelineStep(1, 'Processing 44.1kHz audio stream with FFmpeg...');

      const response = await fetchWithCloudFailover('/api/recognize/file', {
        method: 'POST',
        body: formData,
      });

      advancePipelineStep(2, 'Scanning multi-window acoustic landmarks...');

      if (!response.ok) {
        if (response.status === 413) {
          throw new Error(`This media file (${formatBytes(selectedFile.size)}) exceeds the cloud payload limit (4.5MB). Tip: Run locally or upload a shorter clip.`);
        }
        const errMessage = await extractHttpErrorMessage(response, `Error analyzing media file (Status ${response.status}).`);
        throw new Error(errMessage);
      }

      advancePipelineStep(3, 'Querying global music catalog...');
      const data = await response.json();

      stopPipeline();
      renderResult(data);
    } catch (err) {
      if (err.message === 'Detection cancelled.') return;
      stopPipeline();
      renderError(err.message);
    }
  });

  // ==========================================
  // Live Microphone Capture
  // ==========================================
  btnRecordMic.addEventListener('click', () => {
    if (!isRecording) {
      startMicRecording();
    } else {
      stopMicRecording();
    }
  });

  async function startMicRecording() {
    if (isRecording || isStartingMic) return;
    isStartingMic = true;

    try {
      if (window.ReactNativeWebView) {
        try {
          window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'REQUEST_MIC_PERMISSION' }));
        } catch (_) {}
      }

      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error('Microphone capture requires a secure HTTPS or localhost connection.');
      }

      micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      visualizer.connectStream(micStream);

      isRecording = true;
      btnRecordMic.classList.add('recording');
      micRadarBox.classList.add('recording');
      micStatusText.textContent = 'Listening to ambient audio (15s)... Click mic again to detect early.';
      micStatusText.style.color = 'var(--neon-cyan)';
      micTimer.classList.remove('hidden');

      recordedChunks = [];
      let options = {};
      if (typeof MediaRecorder !== 'undefined') {
        for (const candidate of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/aac']) {
          if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(candidate)) {
            options = { mimeType: candidate };
            break;
          }
        }
      }
      mediaRecorder = new MediaRecorder(micStream, options);

      mediaRecorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) recordedChunks.push(e.data);
      };

      mediaRecorder.onstop = async () => {
        if (micStream) {
          micStream.getTracks().forEach(track => track.stop());
          micStream = null;
        }
        visualizer.disconnectStream();

        const audioBlob = new Blob(recordedChunks, { type: (mediaRecorder && mediaRecorder.mimeType) || 'audio/webm' });
        if (audioBlob.size < 500) {
          micStatusText.textContent = 'Recording too short — please capture at least 2–3 seconds of music.';
          micStatusText.style.color = '#fbbf24';
          return;
        }
        await uploadMicBlob(audioBlob);
      };

      mediaRecorder.start(500);

      let remaining = 15;
      micTimer.textContent = `00:${remaining < 10 ? '0' : ''}${remaining}`;
      clearInterval(micTimerInterval);
      micTimerInterval = setInterval(() => {
        remaining -= 1;
        micTimer.textContent = `00:${remaining < 10 ? '0' : ''}${remaining}`;
        if (remaining <= 0) {
          clearInterval(micTimerInterval);
          if (isRecording) stopMicRecording();
        }
      }, 1000);
    } catch (err) {
      console.error('Microphone access error:', err);
      micStatusText.textContent = err.message && err.message.includes('HTTPS')
        ? err.message
        : 'Microphone access denied or unavailable. Please grant microphone permission in browser/device settings.';
      micStatusText.style.color = '#f87171';
    } finally {
      isStartingMic = false;
    }
  }

  function stopMicRecording() {
    if (!isRecording) return;
    isRecording = false;
    clearInterval(micTimerInterval);
    btnRecordMic.classList.remove('recording');
    micRadarBox.classList.remove('recording');
    micStatusText.textContent = 'Processing ambient recording...';
    micTimer.classList.add('hidden');

    if (mediaRecorder && mediaRecorder.state !== 'inactive') {
      mediaRecorder.stop();
    }
  }

  async function uploadMicBlob(blob) {
    startPipeline('Ingesting ambient microphone recording...');
    advancePipelineStep(0);

    const formData = new FormData();
    const mime = (blob.type || 'audio/webm').toLowerCase();
    const ext = mime.includes('mp4') ? 'mp4' : (mime.includes('ogg') ? 'ogg' : (mime.includes('wav') ? 'wav' : 'webm'));
    formData.append('audio_blob', blob, `ambient_mic.${ext}`);

    try {
      advancePipelineStep(1, 'FFmpeg normalizing ambient capture...');

      const response = await fetchWithCloudFailover('/api/recognize/mic', {
        method: 'POST',
        body: formData,
      });

      advancePipelineStep(2, 'Fingerprinting acoustic spectrogram...');

      if (!response.ok) {
        const msg = await extractHttpErrorMessage(response, 'Error recognizing microphone recording.');
        throw new Error(msg);
      }

      advancePipelineStep(3, 'Cross-referencing music catalogs...');
      const data = await response.json();

      stopPipeline();
      renderResult(data);
    } catch (err) {
      if (err.message === 'Detection cancelled.') return;
      stopPipeline();
      renderError(err.message);
    }
  }

  // ==========================================
  // Pipeline Stepper Logic
  // ==========================================
  function startPipeline(initialMsg) {
    audioPreviewElement.pause();
    coverArtContainer.classList.remove('playing');
    resetPlayerUI();

    pipelineSection.classList.remove('hidden');
    resultSection.classList.add('hidden');
    notFoundSection.classList.add('hidden');
    visualizer.setMode('analyzing');

    pipelineSection.scrollIntoView({ behavior: 'smooth', block: 'center' });

    pipelineHeading.textContent = initialMsg || 'Processing Audio...';
    pipelineStartTime = Date.now();
    pipelineElapsed.textContent = '0.0s';

    stepCards.forEach(c => c.classList.remove('active', 'completed'));

    clearInterval(pipelineTimerInterval);
    pipelineTimerInterval = setInterval(() => {
      const sec = ((Date.now() - pipelineStartTime) / 1000).toFixed(1);
      pipelineElapsed.textContent = `${sec}s`;
    }, 100);
  }

  function advancePipelineStep(stepIndex, msg) {
    if (msg) pipelineHeading.textContent = msg;
    stepCards.forEach((c, idx) => {
      if (idx < stepIndex) {
        c.classList.remove('active');
        c.classList.add('completed');
      } else if (idx === stepIndex) {
        c.classList.add('active');
        c.classList.remove('completed');
      } else {
        c.classList.remove('active', 'completed');
      }
    });
  }

  function stopPipeline(immediate = false) {
    clearInterval(pipelineTimerInterval);
    if (visualizer.mode === 'analyzing') {
      visualizer.setMode('idle');
    }
    if (immediate) {
      pipelineSection.classList.add('hidden');
      return;
    }
    stepCards.forEach(c => c.classList.add('completed'));
    setTimeout(() => {
      pipelineSection.classList.add('hidden');
    }, 350);
  }

  if (btnCancelPipeline) {
    btnCancelPipeline.addEventListener('click', () => {
      userCancelledRequest = true;
      if (activeAbortController) {
        activeAbortController.abort('user-cancel');
      }
      stopPipeline(true);
      showToast('Detection cancelled');
    });
  }

  // ==========================================
  // Render Result Showcase
  // ==========================================
  function formatMatchSourceLabel(source) {
    if (source === 'acoustic_fingerprint') return { text: 'ACOUSTIC FINGERPRINT', cls: 'is-acoustic' };
    if (source === 'content_id') return { text: 'CONTENT ID TAG', cls: 'is-catalog' };
    if (source === 'catalog_lookup') return { text: 'CATALOG MATCH', cls: 'is-catalog' };
    return null;
  }

  async function renderResult(data, options = {}) {
    const { preserveHistoryOrder = false } = options;

    if (!data.matched || !data.song) {
      renderNotFound(data);
      return;
    }

    const song = data.song;
    const matchSource = data.match_source || song.match_source || 'acoustic_fingerprint';

    // Stop any prior preview playback cleanly
    audioPreviewElement.pause();
    coverArtContainer.classList.remove('playing');

    const fallbackArt = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 200 200'><rect width='200' height='200' fill='%231a120c'/><text x='50%' y='50%' font-size='64' text-anchor='middle' dominant-baseline='middle' fill='%23e5a950'>🎵</text></svg>";
    albumCoverImg.src = song.cover_art || fallbackArt;
    albumCoverImg.onerror = () => { albumCoverImg.src = fallbackArt; };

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

    // Setup Preview Audio Player (never auto-animates visualizer until Play starts)
    if (song.preview_url) {
      previewPlayerBox.classList.remove('hidden');
      audioPreviewElement.loop = false;
      if (btnLoopAudio) btnLoopAudio.classList.remove('active');
      audioPreviewElement.src = song.preview_url;
      audioPreviewElement.load();
      resetPlayerUI();
      visualizer.connectAudioElement(audioPreviewElement);
    } else {
      previewPlayerBox.classList.add('hidden');
      audioPreviewElement.src = '';
      resetPlayerUI();
    }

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

    if (song.lyrics && song.lyrics.length > 0) {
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

  // Client-side YouTube metadata fallback when cloud datacenter IPs hit bot verification
  async function resolveYouTubeInBrowser(url) {
    let rawTitle = '';
    let author = '';
    let thumbnail = '';

    const vidMatch = url.match(/(?:v=|\/shorts\/|youtu\.be\/|\/v\/|embed\/|live\/)([a-zA-Z0-9_-]{11})/i);
    const vidId = vidMatch ? vidMatch[1] : null;
    const canonicalUrl = vidId ? `https://www.youtube.com/watch?v=${vidId}` : url;
    if (vidId) {
      thumbnail = `https://i.ytimg.com/vi/${vidId}/hqdefault.jpg`;
    }

    for (const endpoint of [
      `https://noembed.com/embed?url=${encodeURIComponent(canonicalUrl)}`,
      `https://www.youtube.com/oembed?url=${encodeURIComponent(canonicalUrl)}&format=json`,
    ]) {
      if (rawTitle) break;
      try {
        const resp = await fetch(endpoint);
        if (resp.ok) {
          const data = await resp.json();
          if (data.title) {
            rawTitle = data.title;
            author = data.author_name || '';
            if (data.thumbnail_url) thumbnail = data.thumbnail_url;
          }
        }
      } catch (_) {}
    }

    if (!rawTitle) return null;

    let cleanTitle = rawTitle.replace(/#\w+/g, '').replace(/\[.*?\]|\(.*?\)/g, '');
    const noises = [
      'Official Music Video', 'Official Video', 'Music Video', 'Official Audio',
      'Lyric Video', 'Lyrics', '4K Remaster', 'Remastered', 'Visualizer',
      'Full Song', 'Audio', 'Video', 'HQ', 'HD', '4K', 'Shorts', 'Short', 'Topic',
      'Tutorial', 'How To Make', 'For Free', 'Voice Watermark', 'Watermark', 'Viral',
    ];
    noises.forEach(n => {
      cleanTitle = cleanTitle.replace(new RegExp(`\\b${n}\\b`, 'gi'), '');
    });
    cleanTitle = cleanTitle.replace(/["'#]/g, '').replace(/\s{2,}/g, ' ').trim();

    const candidates = [];
    const socialNoiseRe = /^(?:spotlight|tiktok|instagram(?:\s+reels?)?|youtube\s+shorts?|snapchat|posted\s+.*|\d+(?:\.\d+)?[kmb]?\s+(?:likes?|views?|comments?|shares?).*)$/i;
    const parts = rawTitle
      .split(/\s*[-—:|]\s*/)
      .map(s => {
        let seg = s.replace(/#\w+/g, '').replace(/@[\w.-]+/g, '').replace(/\[.*?\]|\(.*?\)/g, '');
        noises.forEach(n => { seg = seg.replace(new RegExp(`\\b${n}\\b`, 'gi'), ''); });
        return seg.replace(/["'#]/g, '').replace(/\s{2,}/g, ' ').trim();
      })
      .filter(s => s.length >= 2 && !socialNoiseRe.test(s) && !/\b\d+(?:\.\d+)?[kmb]?\s+(?:likes?|comments?|shares?)\b/i.test(s));
    if (parts.length >= 2) {
      const sortedParts = [...parts].sort((a, b) => a.length - b.length);
      sortedParts.forEach(p => candidates.push(p));
      candidates.push(`${parts[0]} ${parts[1]}`, `${parts[1]} ${parts[0]}`);
    }
    if (cleanTitle) {
      const flatClean = cleanTitle.replace(/[|]/g, ' ').replace(/\s{2,}/g, ' ').trim();
      if (author && !flatClean.toLowerCase().includes(author.toLowerCase()) && !/channel|records|production|official|vevo/i.test(author)) {
        candidates.push(`${flatClean} ${author}`.trim());
      }
      candidates.push(flatClean);
    }

    let matchedSong = null;
    for (const q of candidates) {
      if (!q || q.length < 2) continue;
      try {
        const itResp = await fetch(`https://itunes.apple.com/search?term=${encodeURIComponent(q)}&entity=song&limit=1`);
        if (itResp.ok) {
          const itJson = await itResp.json();
          if (itJson.resultCount > 0) {
            const item = itJson.results[0];
            const tName = item.trackName || cleanTitle;
            const aName = item.artistName || author || 'Music Artist';
            const qEnc = encodeURIComponent(`${tName} ${aName}`);
            matchedSong = {
              title: tName,
              artist: aName,
              album: item.collectionName || 'Single Release',
              label: 'Music Catalog',
              release_year: item.releaseDate ? item.releaseDate.slice(0, 4) : null,
              genre: item.primaryGenreName || 'Music',
              cover_art: item.artworkUrl100 ? item.artworkUrl100.replace('100x100bb', '600x600bb') : thumbnail,
              preview_url: item.previewUrl || null,
              lyrics: [],
              has_lyrics: false,
              offset_seconds: null,
              match_source: 'catalog_lookup',
              links: {
                spotify: `https://open.spotify.com/search/${qEnc}`,
                apple_music: item.trackViewUrl || `https://music.apple.com/us/search?term=${qEnc}`,
                youtube_music: `https://music.youtube.com/search?q=${qEnc}`,
              },
            };
            break;
          }
        }
      } catch (_) {}
    }

    if (!matchedSong) return null;

    return {
      success: true,
      matched: true,
      match_source: 'catalog_lookup',
      song: matchedSong,
      source_info: {
        source_title: rawTitle,
        source_uploader: author,
        source_thumbnail: thumbnail,
        webpage_url: url,
      },
    };
  }

  async function resolveAndRenderFallbackSong(hint, sourceInfo) {
    const rawTitle = (hint && hint.title) || '';
    if (!rawTitle || /^https?:\/\//i.test(rawTitle.trim())) {
      renderNotFound({
        matched: false,
        message: 'No commercial song recognized from this audio segment. Ensure the audio contains clear music rather than speech or silence.',
        source_info: sourceInfo || {},
      });
      return;
    }

    const rawArtist = hint.artist && hint.artist !== 'Unknown' && hint.artist !== 'Unknown Artist' ? hint.artist : '';
    const thumbnail = hint.thumbnail || (sourceInfo && sourceInfo.source_thumbnail) || '';

    let cleanTitle = rawTitle.replace(/\[.*?\]|\(.*?\)/g, '');
    const noises = [
      'Official Music Video', 'Official Video', 'Music Video', 'Official Audio',
      'Lyric Video', 'Lyrics', '4K Remaster', 'Remastered', 'Visualizer',
      'HD', '4K', 'Full Song', 'Audio', 'Video', 'HQ',
    ];
    noises.forEach(n => {
      cleanTitle = cleanTitle.replace(new RegExp(`\\b${n}\\b`, 'gi'), '');
    });
    cleanTitle = cleanTitle.replace(/["'|#]/g, '').replace(/\s{2,}/g, ' ').trim();

    if (/^https?:\/\//i.test(cleanTitle) || cleanTitle.length < 2) {
      renderNotFound({
        matched: false,
        message: 'No commercial song recognized from this audio segment.',
        source_info: sourceInfo || {},
      });
      return;
    }

    const candidates = [];
    if (rawArtist && !cleanTitle.toLowerCase().includes(rawArtist.toLowerCase())) {
      candidates.push(`${cleanTitle} ${rawArtist}`.trim());
    }
    candidates.push(cleanTitle);

    let matchedSong = null;
    for (const q of candidates) {
      if (!q || q.length < 2) continue;
      try {
        const resp = await fetch(`https://itunes.apple.com/search?term=${encodeURIComponent(q)}&entity=song&limit=1`);
        if (resp.ok) {
          const resJson = await resp.json();
          if (resJson.resultCount > 0) {
            const item = resJson.results[0];
            const tName = item.trackName || cleanTitle;
            const aName = item.artistName || rawArtist || 'Music Artist';
            const qEnc = encodeURIComponent(`${tName} ${aName}`);
            matchedSong = {
              title: tName,
              artist: aName,
              album: item.collectionName || 'Single Release',
              label: 'Music Catalog',
              release_year: item.releaseDate ? item.releaseDate.slice(0, 4) : null,
              genre: item.primaryGenreName || 'Music',
              cover_art: item.artworkUrl100 ? item.artworkUrl100.replace('100x100bb', '600x600bb') : thumbnail,
              preview_url: item.previewUrl || null,
              lyrics: [],
              has_lyrics: false,
              offset_seconds: null,
              match_source: 'catalog_lookup',
              links: {
                spotify: `https://open.spotify.com/search/${qEnc}`,
                apple_music: item.trackViewUrl || `https://music.apple.com/us/search?term=${qEnc}`,
                youtube_music: `https://music.youtube.com/search?q=${qEnc}`,
              },
            };
            break;
          }
        }
      } catch (e) {
        console.warn('Client-side iTunes lookup note:', e);
      }
    }

    if (!matchedSong) {
      renderNotFound({
        matched: false,
        message: 'No matching release found in the global music catalog for that query.',
        source_info: sourceInfo || {},
      });
      return;
    }

    renderResult({
      success: true,
      matched: true,
      match_source: 'catalog_lookup',
      song: matchedSong,
      source_info: sourceInfo || {},
    });
  }

  function renderNotFound(data) {
    audioPreviewElement.pause();
    coverArtContainer.classList.remove('playing');
    resetPlayerUI();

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

  if (btnSearchFallbackHint) {
    btnSearchFallbackHint.addEventListener('click', async () => {
      if (!activeFallbackHint) return;
      startPipeline('Searching catalog for embedded file tag...');
      advancePipelineStep(2, 'Querying global music catalog...');
      await resolveAndRenderFallbackSong(activeFallbackHint, {});
      stopPipeline();
    });
  }

  function renderError(errMsg) {
    let displayMsg = errMsg || 'An unexpected error occurred while analyzing the audio.';
    if (displayMsg.includes('Failed to fetch') || displayMsg.includes('NetworkError') || displayMsg.includes('Load failed')) {
      displayMsg = 'Unable to reach the SonicAM backend. Make sure the server is running or check your internet connection.';
    } else if (/bot|cookies|sign in/i.test(displayMsg)) {
      displayMsg = 'YouTube restricted direct cloud extraction for this link. Tip: Upload the video file directly or play it with the Live Ambient Mic!';
    }
    renderNotFound({
      matched: false,
      message: displayMsg,
    });
  }

  // ==========================================
  // Audio Preview Player Controls
  // ==========================================
  btnPlayPreview.addEventListener('click', () => {
    if (!audioPreviewElement.src) return;
    if (audioPreviewElement.paused) {
      audioPreviewElement.volume = 1.0;
      audioPreviewElement.muted = false;
      audioPreviewElement.play().catch(err => {
        console.warn('Audio play error:', err);
        showToast('Audio preview could not be played in this browser');
      });
    } else {
      audioPreviewElement.pause();
    }
  });

  audioPreviewElement.addEventListener('play', () => {
    playIcon.classList.add('hidden');
    pauseIcon.classList.remove('hidden');
    coverArtContainer.classList.add('playing');
    visualizer.setMode('playback-sim');
  });

  audioPreviewElement.addEventListener('pause', () => {
    playIcon.classList.remove('hidden');
    pauseIcon.classList.add('hidden');
    coverArtContainer.classList.remove('playing');
    if (visualizer.mode === 'playback-sim' || visualizer.mode === 'playback') {
      visualizer.setMode('idle');
    }
  });

  audioPreviewElement.addEventListener('timeupdate', () => {
    const cur = audioPreviewElement.currentTime || 0;
    const dur = audioPreviewElement.duration || 30;
    const pct = Math.min(100, Math.max(0, (cur / dur) * 100));
    progressBarFill.style.width = `${pct}%`;
    playerCurrentTime.textContent = `${formatTime(cur)} / ${formatTime(dur)}`;
  });

  audioPreviewElement.addEventListener('ended', () => {
    resetPlayerUI();
    coverArtContainer.classList.remove('playing');
    visualizer.setMode('idle');
  });

  audioPreviewElement.addEventListener('error', () => {
    resetPlayerUI();
    coverArtContainer.classList.remove('playing');
    visualizer.setMode('idle');
  });

  progressBarContainer.addEventListener('click', (e) => {
    const rect = progressBarContainer.getBoundingClientRect();
    if (!rect.width) return;
    const pct = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    if (audioPreviewElement.duration && !Number.isNaN(audioPreviewElement.duration)) {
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
      showToast(audioPreviewElement.loop ? '🔁 30s Loop: ON' : '➡️ 30s Loop: OFF');
    });
  }

  function resetPlayerUI() {
    playIcon.classList.remove('hidden');
    pauseIcon.classList.add('hidden');
    progressBarFill.style.width = '0%';
    playerCurrentTime.textContent = '0:00 / 0:30';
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

  window.addEventListener('online', () => {
    updateSystemStatusUI('ready', backendMode === 'same-origin' ? 'Engine Ready' : 'Cloud Ready');
    showToast('🌐 Internet connection restored');
  });

  window.addEventListener('offline', () => {
    updateSystemStatusUI('offline', 'Offline');
    showToast('⚠️ No internet connection detected');
  });

  btnIdentifyAnother.addEventListener('click', () => {
    audioPreviewElement.pause();
    coverArtContainer.classList.remove('playing');
    resetPlayerUI();
    visualizer.setMode('idle');
    resultSection.classList.add('hidden');
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (urlInput) urlInput.focus();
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
      img.onerror = () => { img.src = fallbackThumb; };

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
