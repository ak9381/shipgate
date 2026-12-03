// Ship Gate for Android: a native shell around the Ship Gate phone page.
// The screen itself is the web page served at <base>/phone. The shell adds what a browser tab cannot:
// a launcher icon, deep links, the native mic permission, keep-awake during a call, a ring vibration,
// the hardware back button, and an offline screen. The old scripted prototype lives in legacy/.
import { StatusBar } from "expo-status-bar";
import { activateKeepAwakeAsync, deactivateKeepAwake } from "expo-keep-awake";
import * as Linking from "expo-linking";
import { useCallback, useEffect, useRef, useState, type ComponentRef } from "react";
import { BackHandler, PermissionsAndroid, Platform, Pressable, StyleSheet, Text, Vibration, View } from "react-native";
import { SafeAreaProvider, useSafeAreaInsets } from "react-native-safe-area-context";
import { WebView, type WebViewMessageEvent, type WebViewNavigation } from "react-native-webview";

import {
  hostOf,
  normalizeBase,
  OPEN_PHASES,
  parseIncomingLink,
  phoneUrl,
  RINGING_PHASE,
  staysInApp,
} from "./src/shellLinks";

const BASE_URL = normalizeBase(process.env.EXPO_PUBLIC_SHIPGATE_URL);
const GROUND = "#eef1f4";
const INK = "#0d1419";
const MUTED = "#5b6670";
const KEEP_AWAKE_TAG = "shipgate-call";
const RING_PATTERN = [0, 500, 400, 500, 1600];
const RING_MAX_MS = 30000; // stop buzzing after this even if the page is still ringing

// Runs inside the page. It only reads #app[data-phase] and reports it; it changes nothing on the page.
const PHASE_BRIDGE = `
(function () {
  if (window.__shipgateShell) return true;
  window.__shipgateShell = true;
  var last = null;
  function send() {
    var app = document.getElementById("app");
    var phase = app ? app.getAttribute("data-phase") : null;
    if (phase === last) return;
    last = phase;
    if (window.ReactNativeWebView) window.ReactNativeWebView.postMessage(JSON.stringify({ type: "phase", phase: phase }));
  }
  function watch() {
    var app = document.getElementById("app");
    if (!app) return setTimeout(watch, 300);
    new MutationObserver(send).observe(app, { attributes: true, attributeFilter: ["data-phase"] });
    send();
  }
  watch();
  return true;
})();
`;

type LoadError = { title: string; detail: string };

function Shell() {
  const insets = useSafeAreaInsets();
  const web = useRef<ComponentRef<typeof WebView>>(null);
  const canGoBack = useRef(false);
  const ringTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const micAsked = useRef(false);
  const [url, setUrl] = useState(() => phoneUrl(BASE_URL));
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<LoadError | null>(null);
  const [phase, setPhase] = useState<string | null>(null);

  // Deep links: shipgate://gate/<id> and <base>/phone?gate=<id>.
  const openLink = useCallback((incoming: string | null) => {
    const target = parseIncomingLink(incoming, BASE_URL);
    if (!target) return;
    setError(null);
    setUrl(phoneUrl(BASE_URL, target.gateId));
    setReloadKey((k) => k + 1);
  }, []);

  useEffect(() => {
    void Linking.getInitialURL().then(openLink);
    const sub = Linking.addEventListener("url", (event) => openLink(event.url));
    return () => sub.remove();
  }, [openLink]);

  // Hardware back: go back inside the web view, otherwise let Android close the app.
  useEffect(() => {
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      if (!error && canGoBack.current && web.current) {
        web.current.goBack();
        return true;
      }
      return false;
    });
    return () => sub.remove();
  }, [error]);

  const stopRing = useCallback(() => {
    Vibration.cancel();
    if (ringTimer.current) clearTimeout(ringTimer.current);
    ringTimer.current = null;
  }, []);

  // React to the page's phase: ring, keep the screen on during a call, ask for the mic on the first call.
  useEffect(() => {
    const open = phase !== null && OPEN_PHASES.includes(phase);
    if (open) void activateKeepAwakeAsync(KEEP_AWAKE_TAG);
    else void deactivateKeepAwake(KEEP_AWAKE_TAG);

    if (phase === RINGING_PHASE) {
      Vibration.vibrate(RING_PATTERN, true);
      ringTimer.current = setTimeout(stopRing, RING_MAX_MS);
      if (Platform.OS === "android" && !micAsked.current) {
        micAsked.current = true;
        void PermissionsAndroid.check(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO).then((granted) => {
          if (granted) return;
          return PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO, {
            title: "Microphone for Ship Gate calls",
            message: "Ship Gate asks you to say why a change should ship. The phone page uses the mic only during a call.",
            buttonPositive: "Allow",
            buttonNegative: "Not now",
          });
        });
      }
    } else {
      stopRing();
    }
    return undefined;
  }, [phase, stopRing]);

  useEffect(() => () => {
    stopRing();
    void deactivateKeepAwake(KEEP_AWAKE_TAG);
  }, [stopRing]);

  const onMessage = useCallback((event: WebViewMessageEvent) => {
    try {
      const data = JSON.parse(event.nativeEvent.data) as { type?: string; phase?: unknown };
      if (data.type === "phase") setPhase(typeof data.phase === "string" ? data.phase : null);
    } catch {
      // Not ours. Ignore.
    }
  }, []);

  const onNav = useCallback((nav: WebViewNavigation) => {
    canGoBack.current = nav.canGoBack;
  }, []);

  // Only the configured Ship Gate origin loads inside the app. Other links open in the browser.
  const onShouldStart = useCallback((req: { url: string }) => {
    if (staysInApp(req.url, BASE_URL)) return true;
    if (/^https?:/i.test(req.url)) void Linking.openURL(req.url);
    return false;
  }, []);

  const retry = useCallback(() => {
    setError(null);
    setPhase(null);
    setReloadKey((k) => k + 1);
  }, []);

  return (
    <View style={[styles.root, { paddingTop: insets.top, paddingBottom: insets.bottom }]}>
      <StatusBar style="dark" />
      <View style={styles.note} accessibilityRole="text">
        <Text style={styles.noteText} numberOfLines={1}>
          Ship Gate phone page (web) in the app · {hostOf(BASE_URL)}
        </Text>
      </View>
      {error ? (
        <View style={styles.offline}>
          <Text style={styles.offTitle}>{error.title}</Text>
          <Text style={styles.offBody}>{error.detail}</Text>
          <Text style={styles.offBody}>A gate that gets no answer stays held. Nothing ships from a missed call.</Text>
          <Pressable
            accessibilityRole="button"
            onPress={retry}
            style={({ pressed }) => [styles.retry, pressed && styles.retryPressed]}
          >
            <Text style={styles.retryText}>Try again</Text>
          </Pressable>
          <Text style={styles.offHost}>{hostOf(BASE_URL)}</Text>
        </View>
      ) : (
        <WebView
          key={reloadKey}
          ref={web}
          source={{ uri: url }}
          style={styles.web}
          containerStyle={styles.web}
          originWhitelist={["https://*", "http://*"]}
          javaScriptEnabled
          domStorageEnabled
          mediaPlaybackRequiresUserAction={false}
          allowsInlineMediaPlayback
          mediaCapturePermissionGrantType="grantIfSameHostElsePrompt"
          setSupportMultipleWindows={false}
          injectedJavaScript={PHASE_BRIDGE}
          onMessage={onMessage}
          onNavigationStateChange={onNav}
          onShouldStartLoadWithRequest={onShouldStart}
          onError={(e) =>
            setError({
              title: "Can't reach Ship Gate",
              detail: `The phone page did not load (${e.nativeEvent.description || "network error"}).`,
            })
          }
          onHttpError={(e) => {
            if (e.nativeEvent.statusCode >= 500 && staysInApp(e.nativeEvent.url, BASE_URL)) {
              setError({
                title: "Ship Gate is not answering",
                detail: `The server replied ${e.nativeEvent.statusCode}.`,
              });
            }
          }}
          onRenderProcessGone={() => setError({ title: "The page stopped", detail: "The web view closed the page." })}
        />
      )}
    </View>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <Shell />
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: GROUND },
  note: { paddingHorizontal: 16, paddingVertical: 4, backgroundColor: GROUND },
  noteText: { fontSize: 11, color: MUTED, letterSpacing: 0.2 },
  web: { flex: 1, backgroundColor: GROUND },
  offline: { flex: 1, justifyContent: "center", paddingHorizontal: 28, gap: 12 },
  offTitle: { fontSize: 24, fontWeight: "600", color: INK },
  offBody: { fontSize: 15, lineHeight: 21, color: MUTED },
  retry: {
    marginTop: 12,
    alignSelf: "flex-start",
    backgroundColor: INK,
    borderRadius: 999,
    paddingHorizontal: 22,
    paddingVertical: 12,
  },
  retryPressed: { opacity: 0.8 },
  retryText: { color: GROUND, fontSize: 15, fontWeight: "600" },
  offHost: { marginTop: 8, fontSize: 12, color: MUTED },
});
