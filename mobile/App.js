import React, { useRef, useState, useEffect } from 'react';
import {
  StyleSheet,
  View,
  BackHandler,
  Platform,
  Linking,
  Alert,
  StatusBar,
  PermissionsAndroid
} from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { WebView } from 'react-native-webview';
import { BUNDLED_HTML } from './assets/bundled_html';

// 24/7 Global Cloud Recognition Engine (Live Vercel Production Deployment)
const CLOUD_BACKEND_URL = 'https://anything-to-audio-am.vercel.app';

export default function App() {
  const webViewRef = useRef(null);
  const [canGoBack, setCanGoBack] = useState(false);

  // Request Microphone and Media permissions on Android app startup safely
  useEffect(() => {
    async function requestAndroidPermissions() {
      if (Platform.OS !== 'android') return;
      try {
        const toCheck = [];
        if (PermissionsAndroid.PERMISSIONS && PermissionsAndroid.PERMISSIONS.RECORD_AUDIO) {
          toCheck.push(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO);
        }
        if (Platform.Version >= 33) {
          if (PermissionsAndroid.PERMISSIONS && PermissionsAndroid.PERMISSIONS.READ_MEDIA_AUDIO) {
            toCheck.push(PermissionsAndroid.PERMISSIONS.READ_MEDIA_AUDIO);
          }
        } else if (PermissionsAndroid.PERMISSIONS && PermissionsAndroid.PERMISSIONS.READ_EXTERNAL_STORAGE) {
          toCheck.push(PermissionsAndroid.PERMISSIONS.READ_EXTERNAL_STORAGE);
        }
        const valid = toCheck.filter(p => typeof p === 'string' && p.length > 0);
        if (valid.length > 0) {
          await PermissionsAndroid.requestMultiple(valid);
        }
      } catch (err) {
        console.warn('Android permissions request notice:', err);
      }
    }

    const timer = setTimeout(() => {
      requestAndroidPermissions();
    }, 600);
    return () => clearTimeout(timer);
  }, []);

  // Handle messages from WebView (e.g. explicit microphone re-request)
  const handleMessage = async (event) => {
    try {
      const data = JSON.parse(event.nativeEvent.data);
      if (data.type === 'REQUEST_MIC_PERMISSION' && Platform.OS === 'android') {
        await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO, {
          title: 'Microphone Permission',
          message: 'SonicAM needs microphone access to listen to ambient songs and detect music.',
          buttonPositive: 'Allow',
          buttonNegative: 'Deny'
        });
      }
    } catch (_) {}
  };

  const injectedJavaScriptBeforeContentLoaded = `
    (function() {
      window.SONICAM_BACKEND_URL = "${CLOUD_BACKEND_URL}";
      window.SONICAM_IS_MOBILE_APP = true;
    })();
    true;
  `;

  const injectedJavaScript = `
    (function() {
      window.SONICAM_BACKEND_URL = "${CLOUD_BACKEND_URL}";
      window.SONICAM_IS_MOBILE_APP = true;
      if (document.body) {
        document.body.classList.add('is-mobile-app');
      }
    })();
    true;
  `;

  // Android Hardware Back Button Navigation
  useEffect(() => {
    if (Platform.OS !== 'android') return;

    const onBackPress = () => {
      if (canGoBack && webViewRef.current) {
        webViewRef.current.goBack();
        return true;
      }

      Alert.alert('Exit SonicAM', 'Are you sure you want to close SonicAM?', [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Exit', onPress: () => BackHandler.exitApp() }
      ]);
      return true;
    };

    const backHandler = BackHandler.addEventListener('hardwareBackPress', onBackPress);
    return () => backHandler.remove();
  }, [canGoBack]);

  // External Link Interceptor (Opens Spotify, Apple Music, YouTube, Shazam in native apps)
  const handleShouldStartLoad = (request) => {
    const { url } = request;

    if (
      url === 'about:blank' ||
      url.startsWith('data:') ||
      url.startsWith('blob:') ||
      url === CLOUD_BACKEND_URL ||
      url === `${CLOUD_BACKEND_URL}/`
    ) {
      return true;
    }

    Linking.openURL(url).catch(() => {});
    return false;
  };

  return (
    <SafeAreaProvider>
      <StatusBar barStyle="light-content" backgroundColor="#0c0907" />

      <SafeAreaView style={styles.safeArea}>
        <View style={styles.container}>
          <WebView
            ref={webViewRef}
            source={{ html: BUNDLED_HTML, baseUrl: CLOUD_BACKEND_URL }}
            style={styles.webView}
            injectedJavaScriptBeforeContentLoaded={injectedJavaScriptBeforeContentLoaded}
            injectedJavaScript={injectedJavaScript}
            onMessage={handleMessage}
            mediaPlaybackRequiresUserAction={false}
            allowsInlineMediaPlayback={true}
            mediaCapturePermissionGrantType="grant"
            allowFileAccess={true}
            allowFileAccessFromFileURLs={true}
            allowUniversalAccessFromFileURLs={true}
            mixedContentMode="always"
            textZoom={100}
            setSupportMultipleWindows={false}
            javaScriptCanOpenWindowsAutomatically={true}
            userAgent="SonicAMMobile/1.2.5"
            domStorageEnabled={true}
            javaScriptEnabled={true}
            androidHardwareAccelerationDisabled={false}
            originWhitelist={['*']}
            onNavigationStateChange={(navState) => {
              setCanGoBack(navState.canGoBack);
            }}
            onShouldStartLoadWithRequest={handleShouldStartLoad}
            onError={(syntheticEvent) => {
              console.warn('WebView error event:', syntheticEvent.nativeEvent);
            }}
            onHttpError={(syntheticEvent) => {
              console.warn('WebView HTTP error:', syntheticEvent.nativeEvent.statusCode);
            }}
          />
        </View>
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: '#0c0907',
  },
  container: {
    flex: 1,
    backgroundColor: '#0c0907',
  },
  webView: {
    flex: 1,
    backgroundColor: '#0c0907',
  },
});
