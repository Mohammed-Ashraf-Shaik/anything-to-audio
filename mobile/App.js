import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, Alert, AppState, BackHandler, Linking, Platform, Pressable,
  Share, StatusBar, StyleSheet, Text, View,
} from 'react-native';
import * as Clipboard from 'expo-clipboard';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { WebView } from 'react-native-webview';
import { AUDIO_READER, BUNDLED_HTML, BACKEND_URL } from './assets/bundled_html';
import { resolveSocialCredit } from './social-credits';

// A stable HTTPS origin enables getUserMedia and persistent local history.
const source = { html: BUNDLED_HTML, baseUrl: BACKEND_URL + '/' };

function shouldNavigate({ url }) {
  if (url === 'about:blank' || url === BACKEND_URL || url === source.baseUrl) return true;
  if (/^https?:\/\//i.test(url)) {
    Linking.openURL(url).catch(() => Alert.alert('Unable to open this link'));
  }
  return false;
}

export default function App() {
  const webView = useRef(null);
  const lookup = useRef(null);
  const [generation, setGeneration] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const appState = AppState.addEventListener('change', state => {
      if (state === 'background') {
        webView.current?.injectJavaScript('window.dispatchEvent(new Event("sonicam-background")); true;');
      }
    });
    const back = Platform.OS === 'android' && BackHandler.addEventListener('hardwareBackPress', () => {
      if (!webView.current) return false;
      webView.current.injectJavaScript(`
        if (!window.sonicamBack || !window.sonicamBack()) {
          window.ReactNativeWebView.postMessage('{"type":"EXIT"}');
        }
        true;
      `);
      return true;
    });
    return () => {
      lookup.current?.controller.abort();
      appState.remove();
      if (back) back.remove();
    };
  }, []);

  const handleMessage = async ({ nativeEvent }) => {
    // Only the local, bundled page gets native actions.
    if (![source.baseUrl, BACKEND_URL, 'about:blank'].includes(nativeEvent.url)) return;
    let data;
    try { data = JSON.parse(nativeEvent.data); } catch { return; }
    if (!data) return;
    if (data.type === 'EXIT' && Platform.OS === 'android') {
      Alert.alert('Close SonicAM?', '', [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Close', onPress: () => BackHandler.exitApp() },
      ]);
    } else if (data.type === 'CANCEL_SOCIAL') {
      if (lookup.current?.id === data.id) lookup.current?.controller.abort();
    } else if (data.type === 'LOOKUP_SOCIAL' && Number.isSafeInteger(data.id)) {
      lookup.current?.controller.abort();
      const job = { controller: new AbortController(), id: data.id };
      lookup.current = job;
      const timeout = setTimeout(() => job.controller.abort(), 14500);
      try {
        const song = await resolveSocialCredit(data.target, job.controller.signal);
        if (job !== lookup.current || job.controller.signal.aborted) return;
        const detail = JSON.stringify({ id: job.id, song });
        webView.current?.injectJavaScript(
          'window.dispatchEvent(new CustomEvent("sonicam-social", {detail:' + detail + '})); true;'
        );
      } finally {
        clearTimeout(timeout);
        if (job === lookup.current) lookup.current = null;
      }
    } else if (data.type === 'LOAD_AUDIO_READER') {
      webView.current?.injectJavaScript(AUDIO_READER);
    } else if (data.type === 'PASTE') {
      // The WebView Clipboard API is unavailable on many Android versions.
      const text = await Clipboard.getStringAsync().catch(() => '');
      webView.current?.injectJavaScript(
        `window.dispatchEvent(new CustomEvent("sonicam-paste", {detail: ${JSON.stringify(text.slice(0, 8192))}})); true;`
      );
    } else if (data.type === 'SHARE' && typeof data.message === 'string') {
      Share.share({ message: data.message }).catch(() => Alert.alert('Unable to share this song'));
    }
  };

  return (
    <SafeAreaProvider>
      <StatusBar barStyle="light-content" backgroundColor="#0c0907" />
      <SafeAreaView style={styles.container}>
        {failed ? (
          <View style={styles.recovery}>
            <Text style={styles.text}>SonicAM couldn’t open. Reload the app or update Android System WebView.</Text>
            <Pressable style={styles.retry} accessibilityRole="button" onPress={() => {
              setGeneration(value => value + 1);
              setFailed(false);
            }}>
              <Text style={styles.label}>Reload SonicAM</Text>
            </Pressable>
            <Pressable accessibilityRole="link" style={styles.browserLink} onPress={() => {
              Linking.openURL(source.baseUrl).catch(() => Alert.alert('Unable to open a browser'));
            }}>
              <Text style={styles.text}>Open in browser</Text>
            </Pressable>
          </View>
        ) : (
          <WebView
            key={generation}
            ref={webView}
            style={styles.container}
            source={source}
            startInLoadingState
            renderLoading={() => (
              <View style={[StyleSheet.absoluteFill, styles.recovery, styles.container]}>
                <ActivityIndicator color="#e5a950" />
                <Text style={styles.text}>Opening SonicAM…</Text>
              </View>
            )}
            androidLayerType={generation ? 'software' : 'none'}
            originWhitelist={['*']}
            onMessage={handleMessage}
            onLoadStart={() => lookup.current?.controller.abort()}
            onShouldStartLoadWithRequest={shouldNavigate}
            onError={() => setFailed(true)}
            onRenderProcessGone={() => setFailed(true)}
            onContentProcessDidTerminate={() => setFailed(true)}
            allowsInlineMediaPlayback
            mediaPlaybackRequiresUserAction={false}
            setSupportMultipleWindows={false}
            mixedContentMode="never"
            domStorageEnabled
            javaScriptEnabled
            applicationNameForUserAgent="SonicAM/1.3.1"
          />
        )}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#0c0907' },
  recovery: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 32 },
  text: { color: '#faf5ed', fontSize: 17, textAlign: 'center', marginBottom: 20 },
  retry: { padding: 16, borderRadius: 12, backgroundColor: '#e5a950' },
  browserLink: { padding: 16 },
  label: { fontWeight: '700', color: '#0c0907' },
});
