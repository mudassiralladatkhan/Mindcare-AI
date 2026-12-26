// Measures an audio file away from the page itself, so that every button keeps working meanwhile.
import { analyseRecording } from './voice-analysis.js';

self.onmessage = ({ data }) => {
  const result = analyseRecording(data.channels, data.sampleRate, (progress) => self.postMessage({ progress }));
  self.postMessage({ result });
};
