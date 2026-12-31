/**
 * Modular, replaceable Voice Interaction Service for STUDENT OS.
 *
 * Uses Browser Web Speech API (STT) and SpeechSynthesis (TTS) out of the box
 * with zero paid keys required. Both adapters can be swapped with Whisper /
 * external cloud TTS providers without changing UI components.
 */

const SpeechRecognitionImpl =
  typeof window !== "undefined"
    ? window.SpeechRecognition || window.webkitSpeechRecognition
    : null;

export function isSttSupported() {
  return Boolean(SpeechRecognitionImpl);
}

export function isTtsSupported() {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

export function createSpeechRecognizer({ onInterim, onResult, onError, onEnd, lang = "en-US" }) {
  if (!SpeechRecognitionImpl) {
    return null;
  }
  const recognition = new SpeechRecognitionImpl();
  recognition.lang = lang;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;
  recognition.continuous = false;

  let finalTranscript = "";

  recognition.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const text = event.results[i][0]?.transcript || "";
      if (event.results[i].isFinal) {
        finalTranscript += text;
      } else {
        interim += text;
      }
    }
    if (interim && onInterim) onInterim(finalTranscript + interim);
    if (finalTranscript.trim() && !interim && onResult) {
      onResult(finalTranscript.trim());
    }
  };

  recognition.onerror = (event) => {
    const code = event?.error || "unknown";
    const friendlyMap = {
      "not-allowed": "Microphone permission denied. Enable microphone access in your browser settings.",
      "no-speech": "No speech detected. Tap the mic and try again.",
      "audio-capture": "No microphone was found on this device.",
      network: "Speech recognition network error. You can type your message instead.",
      aborted: "Voice capture stopped.",
    };
    if (onError) onError(friendlyMap[code] || `Voice input error (${code}). Please retry or type.`);
  };

  recognition.onend = () => {
    if (onEnd) onEnd(finalTranscript.trim());
  };

  return {
    start: () => {
      finalTranscript = "";
      recognition.start();
    },
    stop: () => {
      try {
        recognition.stop();
      } catch {
        /* already stopped */
      }
    },
    abort: () => {
      try {
        recognition.abort();
      } catch {
        /* ignore */
      }
    },
  };
}

export function cleanTextForSpeech(text) {
  return String(text || "")
    .replace(/```[\s\S]*?```/g, "")
    .replace(/[#*`_~]/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

export function speakText(text, { onStart, onEnd, onError, rate = 1.0 } = {}) {
  if (!isTtsSupported()) {
    if (onError) onError("Text-to-speech is not supported in this browser.");
    return false;
  }
  stopSpeaking();
  const clean = cleanTextForSpeech(text);
  if (!clean) return false;

  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = "en-US";
  utterance.rate = rate;
  utterance.pitch = 1.0;

  if (onStart) utterance.onstart = onStart;
  if (onEnd) utterance.onend = onEnd;
  utterance.onerror = () => {
    if (onError) onError("Unable to play spoken response.");
  };

  window.speechSynthesis.speak(utterance);
  return true;
}

export function stopSpeaking() {
  if (isTtsSupported()) {
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }
  }
}
