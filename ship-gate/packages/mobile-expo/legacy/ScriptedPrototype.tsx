import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";

import { listGates, readVoice, speak, startRelease, voiceSocketUrl, type GateSummary } from "../src/api";
import { liveStatus } from "../src/geminiLive";
import { startDeviceRelay } from "../src/deviceVoice";
import { listenOnce } from "../src/localListen";
import { speakGateText } from "../src/localVoice";
import { nextScriptedLine } from "../src/scriptedAudio";

type Line = { id: string; who: "phone" | "gate"; text: string };

export default function App() {
  const live = liveStatus();
  const [lines, setLines] = useState<Line[]>([
    { id: "hello", who: "gate", text: "Decisions happen on this phone. The desk can only stop or pause." },
  ]);
  const [gate, setGate] = useState<GateSummary | null>(null);
  const [prompt, setPrompt] = useState("Waiting for a gate.");
  const [askingWhy, setAskingWhy] = useState(false);
  const [alerted, setAlerted] = useState(false);
  const [remaining, setRemaining] = useState<number | null>(null);
  const [listenNote, setListenNote] = useState("Decisions are spoken. Not a live Gemini session.");
  const [sessionState, setSessionState] = useState("");
  const [scriptIndex, setScriptIndex] = useState(0);
  const harness = process.env.EXPO_PUBLIC_SHIPGATE_HARNESS === "1";
  const [error, setError] = useState("");
  const [releaseLine, setReleaseLine] = useState("ship demo-payments");

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const gates = await listGates();
        const current = gates.find((item) => item.session_id) ?? null;
        if (stop) return;
        setGate(current);
        setError("");
        if (!current?.session_id) {
          setPrompt("No gate is waiting on you.");
          setAskingWhy(false);
          return;
        }
        const view = await readVoice(current.session_id);
        if (stop) return;
        setPrompt(view.session.prompt);
        setAskingWhy(view.session.state === "asking_why");
        setSessionState(view.session.state);
        if (view.session.state === "closed") setAlerted(false);
        if (typeof view.session.silence_remaining_s === "number") setRemaining(view.session.silence_remaining_s);
        else if (view.session.state !== "awaiting_decision") setRemaining(null);
      } catch {
        if (!stop) setError("The gate API is unreachable. Nothing will be released.");
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), 1500);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (!gate?.session_id) return;
    if (sessionState !== "awaiting_decision" && !alerted) return;
    const heard = listenOnce((text) => {
      void say(text);
    });
    setListenNote(heard.note);
    return () => heard.stop();
  }, [gate?.session_id, sessionState, alerted]);

  useEffect(() => {
    if (!alerted || remaining == null) return;
    const timer = setInterval(() => {
      setRemaining((value) => (value == null || value <= 0 ? value : value - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [alerted, remaining == null]);

  useEffect(() => {
    if (!gate?.session_id) return;
    const socket = new WebSocket(voiceSocketUrl(gate.session_id));
    let pongs = 0;
    let sawSession = false;
    let acked = false;
    socket.onmessage = (event) => {
      const message = JSON.parse(String(event.data)) as {
        type?: string;
        prompt?: string;
        seq?: number;
        server_ns?: number;
        reason?: string;
        silence_remaining_s?: number | null;
      };
      if (message.type === "session") {
        sawSession = true;
        return;
      }
      if (message.type === "clock_ping") {
        socket.send(
          JSON.stringify({
            type: "clock_pong",
            seq: message.seq,
            client_ts_ns: Date.now() * 1_000_000,
            server_ns: message.server_ns,
          }),
        );
        pongs += 1;
        if (pongs >= 3 && sawSession && !acked) {
          acked = true;
          socket.send(
            JSON.stringify({
              type: "alert_ack",
              session_id: gate.session_id,
              client_ts_ns: Date.now() * 1_000_000,
            }),
          );
        }
        return;
      }
      if (message.type === "alert") {
        const spoken = message.prompt || "Rollout errors jumped. Stay quiet to roll back. Do not widen.";
        setAlerted(true);
        setSessionState("awaiting_decision");
        if (typeof message.silence_remaining_s === "number") setRemaining(message.silence_remaining_s);
        setPrompt(spoken);
        setLines((prev) => [...prev, { id: `${Date.now()}-alert`, who: "gate", text: spoken }]);
        speakGateText(spoken);
        return;
      }
      if (message.type === "ask_why") {
        const asked = message.prompt || "Why?";
        setAskingWhy(true);
        setPrompt(asked);
        setLines((prev) => [...prev, { id: `${Date.now()}-why`, who: "gate", text: asked }]);
      }
    };
    return () => socket.close();
  }, [gate?.session_id]);

  function push(who: Line["who"], text: string) {
    setLines((prev) => [...prev, { id: `${Date.now()}-${who}`, who, text }]);
  }

  async function say(text: string) {
    if (/^ship\s+\S+/i.test(text.trim())) {
      push("phone", text);
      try {
        await startRelease(text.trim());
        setError("");
      } catch (err) {
        setError(err instanceof Error ? err.message : "The gate refused that.");
      }
      return;
    }
    if (!gate?.session_id) return;
    push("phone", text);
    try {
      await speak(gate.session_id, text, gate.artefact_sha256);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The gate refused that.");
    }
  }

  return (
    <View style={styles.screen}>
      <StatusBar style="light" />
      <Text style={styles.kicker}>Ship Gate phone</Text>
      <TextInput
        accessibilityLabel="Release line"
        value={releaseLine}
        onChangeText={setReleaseLine}
        onSubmitEditing={() => void say(releaseLine)}
        style={styles.meta}
      />
      <View style={styles.orb} />
      <Text style={styles.prompt}>{prompt}</Text>
      <Text style={styles.meta}>A held install opens here and speaks why. The reviewer question is the next line you hear. A go before that review passes is not accepted. The reviewer in this build is fake and is not Gemini. Silence keeps the change blocked. A shield loads only when you say load it with its hash.</Text>
      <Text style={styles.meta}>{live.label}</Text>
      {gate ? (
        <Text style={styles.meta}>
          {gate.repo} · {gate.artefact_sha256.slice(0, 12)} · {gate.provider_label}
        </Text>
      ) : null}
      <ScrollView style={styles.transcript}>
        {lines.map((line) => (
          <Text key={line.id} style={line.who === "phone" ? styles.mine : styles.theirs}>
            {line.text}
          </Text>
        ))}
      </ScrollView>
      {error ? <Text style={styles.error}>{error}</Text> : null}
      {alerted ? (
        <Text style={styles.meta}>
          {remaining == null ? "Silence deadline is not armed." : `Silence rolls back in ${Math.ceil(remaining)}s. Do not widen.`}
        </Text>
      ) : null}
      <Pressable
        style={styles.choice}
        onPress={() => {
          if (!gate?.session_id) return;
          const relay = startDeviceRelay(gate.session_id);
          setListenNote(relay.note);
        }}
      >
        <Text style={styles.choiceText}>Live relay</Text>
      </Pressable>
      <Pressable
        style={styles.choice}
        onPress={() => {
          const heard = listenOnce((text) => {
            speakGateText(text);
            void say(text);
          });
          setListenNote(heard.note);
        }}
      >
        <Text style={styles.choiceText}>Listen</Text>
      </Pressable>
      <Text style={styles.meta}>{listenNote}</Text>
      {harness ? (
        <Pressable
          style={styles.choice}
          onPress={() => {
            const next = nextScriptedLine(scriptIndex);
            setScriptIndex(next.index);
            void say(next.text);
          }}
        >
          <Text style={styles.choiceText}>Test harness line</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "#14110e", padding: 22, paddingTop: 64 },
  kicker: { color: "#e4c7a4", letterSpacing: 2, textTransform: "uppercase", fontSize: 12 },
  orb: {
    width: 92,
    height: 92,
    borderRadius: 46,
    backgroundColor: "#c46b2c",
    alignSelf: "center",
    marginVertical: 18,
  },
  prompt: { color: "#f6f1e8", fontSize: 28, lineHeight: 34, textAlign: "center" },
  meta: { color: "#b7aa9e", textAlign: "center", marginTop: 8, fontSize: 12 },
  transcript: { flex: 1, marginTop: 18 },
  mine: { color: "#f6f1e8", textAlign: "right", marginVertical: 6, fontSize: 16 },
  theirs: { color: "#e4c7a4", marginVertical: 6, fontSize: 16 },
  error: { color: "#ffb4a2", marginBottom: 8 },
  choice: {
    backgroundColor: "#f6f1e8",
    borderRadius: 999,
    paddingVertical: 12,
    paddingHorizontal: 16,
    alignSelf: "center",
    marginTop: 8,
  },
  choiceText: { color: "#241c16", fontWeight: "600" },
});
