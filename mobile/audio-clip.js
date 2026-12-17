// Runs inside the bundled WebView. Read encoded audio packets on demand instead
// of decoding the entire movie into PCM or cutting the MP4 before its index.
import {
  ALL_FORMATS, BlobSource, BufferTarget, EncodedAudioPacketSource,
  EncodedPacketSink, Input, Mp4OutputFormat, Output, UrlSource, WebMOutputFormat,
} from 'mediabunny';

window.sonicamAudioClip = async (file, signal) => {
  const remote = typeof file === 'string';
  if (remote && !/^https:\/\/(?:[\w-]+\.)+(?:cdninstagram\.com|fbcdn\.net)\//i.test(file)) return null;
  if (signal.aborted) return null;
  const cache = { maxCacheSize: 4 * 1024 * 1024 };
  const input = new Input({
    formats: ALL_FORMATS,
    source: remote ? new UrlSource(file, {
      ...cache, getRetryDelay: () => null,
      requestInit: { credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer' },
    }) : new BlobSource(file, cache),
  });
  const dispose = () => input.dispose();
  signal.addEventListener('abort', dispose, { once: true });
  const timer = remote ? setTimeout(dispose, 16000) : null;
  try {
    const track = await input.getPrimaryAudioTrack();
    if (!track) return null;
    const codec = await track.getCodec();
    const format = codec === 'opus' || codec === 'vorbis'
      ? new WebMOutputFormat() : new Mp4OutputFormat();
    if (!format.getSupportedAudioCodecs().includes(codec)) return null;
    const decoderConfig = await track.getDecoderConfig();
    if (!decoderConfig) return null;

    const target = new BufferTarget();
    const output = new Output({ format, target });
    const source = new EncodedAudioPacketSource(codec);
    output.addAudioTrack(source);
    await output.start();

    let start = null;
    let bytes = 0;
    for await (const packet of new EncodedPacketSink(track).packets()) {
      if (signal.aborted) return null;
      if (start === null) start = packet.timestamp;
      const timestamp = packet.timestamp - start;
      if (timestamp >= 45 || bytes + packet.data.byteLength > 3800000) break;
      await source.add(packet.clone({ timestamp }), bytes ? undefined : { decoderConfig });
      bytes += packet.data.byteLength;
    }
    if (!bytes) {
      await output.cancel();
      return null;
    }
    await output.finalize();
    if (target.buffer.byteLength > 4 * 1024 * 1024) return null;
    return format instanceof WebMOutputFormat
      ? new File([target.buffer], 'clip.webm', { type: 'audio/webm' })
      : new File([target.buffer], 'clip.m4a', { type: 'audio/mp4' });
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', dispose);
    dispose();
  }
};
