import { zipSync } from 'fflate';

// A same-origin worker keeps folder packing off the UI thread without blob workers.
self.onmessage = (event: MessageEvent<Record<string, Uint8Array>>) => {
  try {
    const bytes = zipSync(event.data, { level: 1 });
    self.postMessage({ bytes }, { transfer: [bytes.buffer as ArrayBuffer] });
  } catch (error) {
    self.postMessage({ error: error instanceof Error ? error.message : 'Archive failed' });
  }
};
