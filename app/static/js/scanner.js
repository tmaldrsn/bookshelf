/* Camera barcode scanning: native BarcodeDetector, else bundled ZXing. */

// ---------- Barcode scanner ----------

let stopScanner = null;
let token = 0;          // bumped by every start and stop, so a start that finishes late can see it was cancelled
let resumeFn = null;    // what to call to turn the camera back on after the app was in the background
let paused = null;

function stopNow() {
  if (stopScanner) { try { stopScanner(); } catch { /* already stopped */ } stopScanner = null; }
}

/** Stop the camera for good: leaving the page, or a code was accepted. Cancels a start still in flight. */
export function stopCamera() {
  token++;
  resumeFn = null;
  paused = null;
  stopNow();
}

/** Register how to restart the camera when the app comes back to the foreground (cleared by stopCamera). */
export function onCameraResume(fn) { resumeFn = fn; }

// The camera light stays on while the app is in the background, so switch it off and back on.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    if (resumeFn) { paused = resumeFn; token++; stopNow(); }
  } else if (paused) {
    const restart = paused;
    paused = null;
    restart();
  }
});

function loadScript(src) {
  return new Promise((resolve, reject) => {
    if ([...document.scripts].some((s) => s.src.endsWith(src))) return resolve();
    const el = document.createElement('script');
    el.src = src; el.onload = resolve; el.onerror = () => reject(new Error('Could not load barcode library'));
    document.head.appendChild(el);
  });
}

const ISBN_BARCODE = /^97[89]\d{10}$/;

/** Start the rear camera and call onCode(isbn13) once for the first book barcode seen. */
export async function startScanner(video, onCode) {
  const mine = ++token;
  const alive = () => mine === token;
  try {
    await start(video, onCode, alive);
  } catch (e) {
    if (alive()) throw e;   // a start that was cancelled in the meantime fails quietly
  }
}

async function start(video, onCode, alive) {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error(window.isSecureContext
      ? 'This browser cannot access the camera.'
      : 'The camera needs a secure (https) connection. Open the app through your https address, or type the ISBN below.');
  }
  let done = false;
  const accept = (text) => {
    if (done || !ISBN_BARCODE.test(text)) return;
    done = true;
    if (navigator.vibrate) navigator.vibrate(60);
    onCode(text);
  };
  const constraints = { video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false };

  if ('BarcodeDetector' in window) {
    // Some devices misbehave when formats are filtered, so ask for what's supported and filter ourselves.
    let formats = ['ean_13', 'upc_a', 'ean_8'];
    try { const sup = await BarcodeDetector.getSupportedFormats(); formats = formats.filter((f) => sup.includes(f)); } catch { /* keep default */ }
    if (!alive()) return;
    const detector = formats.length ? new BarcodeDetector({ formats }) : new BarcodeDetector();
    const stream = await openCamera(video, constraints, alive);
    if (!stream) return;
    focusContinuously(stream);
    const timer = setInterval(async () => {
      if (done || video.readyState < 2) return;
      try { (await detector.detect(video)).forEach((c) => accept(c.rawValue)); } catch { /* frame not ready */ }
    }, 100);
    stopScanner = () => { clearInterval(timer); stream.getTracks().forEach((t) => t.stop()); video.srcObject = null; };
    return;
  }

  // Fallback (iPhone, any browser): bundled ZXing decoder, fed by our own frame loop.
  await loadScript('/static/vendor/zxing.min.js');
  if (!alive()) return;
  const reader = zxingReader();
  const stream = await openCamera(video, constraints, alive);
  if (!stream) return;
  focusContinuously(stream);
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  let n = 0;
  const timer = setInterval(() => {
    if (done || video.readyState < 2 || !video.videoWidth) return;
    // Alternate between the middle band (where you aim) and the whole frame.
    const vw = video.videoWidth, vh = video.videoHeight;
    const full = n++ % 3 === 2;
    const sw = full ? vw : Math.round(vw * 0.9), sh = full ? vh : Math.round(vh * 0.4);
    const sx = (vw - sw) / 2, sy = (vh - sh) / 2;
    const scale = Math.min(1, 1280 / sw);
    canvas.width = Math.round(sw * scale); canvas.height = Math.round(sh * scale);
    ctx.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    const text = decodeCanvas(canvas, reader);
    if (text) accept(text);
  }, 120);
  stopScanner = () => { clearInterval(timer); stream.getTracks().forEach((t) => t.stop()); video.srcObject = null; };
}

/** getUserMedia + play, but release the camera at once if the scanner was stopped while it was starting. */
async function openCamera(video, constraints, alive) {
  const stream = await navigator.mediaDevices.getUserMedia(constraints);
  const release = () => { stream.getTracks().forEach((t) => t.stop()); video.srcObject = null; };
  if (!alive()) { release(); return null; }
  video.srcObject = stream;
  try { await video.play(); } catch (e) { release(); throw e; }
  if (!alive()) { release(); return null; }
  return stream;
}

function zxingReader() {
  const hints = new Map([[ZXing.DecodeHintType.POSSIBLE_FORMATS, [ZXing.BarcodeFormat.EAN_13, ZXing.BarcodeFormat.UPC_A]],
                         [ZXing.DecodeHintType.TRY_HARDER, true]]);
  const reader = new ZXing.MultiFormatReader();
  reader.setHints(hints);
  return reader;
}

/** Decode a canvas with ZXing, trying two binarizers. Returns the text or ''. */
function decodeCanvas(canvas, reader) {
  const source = new ZXing.HTMLCanvasElementLuminanceSource(canvas);
  for (const Binarizer of [ZXing.HybridBinarizer, ZXing.GlobalHistogramBinarizer]) {
    try { return reader.decode(new ZXing.BinaryBitmap(new Binarizer(source))).getText(); } catch { /* not found, try next */ }
  }
  return '';
}

/** Decode a still photo (taken with the phone's own camera app, which focuses far better than a video feed). */
export async function decodePhoto(file) {
  await loadScript('/static/vendor/zxing.min.js');
  const reader = zxingReader();
  const bmp = await createImageBitmap(file);
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  for (const maxSide of [1600, 1000, 2400, 700]) {
    const scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height));
    for (const crop of [1, 0.6]) { // whole photo, then the middle
      const sw = bmp.width * crop, sh = bmp.height * crop;
      canvas.width = Math.round(sw * scale); canvas.height = Math.round(sh * scale);
      ctx.drawImage(bmp, (bmp.width - sw) / 2, (bmp.height - sh) / 2, sw, sh, 0, 0, canvas.width, canvas.height);
      const text = decodeCanvas(canvas, reader);
      if (ISBN_BARCODE.test(text)) return text;
    }
  }
  return '';
}

/** Ask the camera for continuous autofocus (barcodes are small, so a soft image never decodes). */
function focusContinuously(stream) {
  try {
    const track = stream.getVideoTracks()[0];
    const caps = track.getCapabilities ? track.getCapabilities() : {};
    const adv = {};
    if (caps.focusMode?.includes('continuous')) adv.focusMode = 'continuous';
    if (Object.keys(adv).length) track.applyConstraints({ advanced: [adv] });
  } catch { /* not supported */ }
}

/** A sentence a person can act on, instead of the browser's "Requested device not found". */
export function cameraMessage(e) {
  const tail = 'You can still type the ISBN below or take a photo of the barcode.';
  switch (e && e.name) {
    case 'NotAllowedError':
    case 'SecurityError': return `Camera permission was denied. Allow it in your browser settings. ${tail}`;
    case 'NotFoundError':
    case 'OverconstrainedError': return `No camera was found on this device. ${tail}`;
    case 'NotReadableError':
    case 'AbortError': return `The camera is busy or could not start. Close other apps using it and try again. ${tail}`;
    default: return e && e.message ? `${e.message} ${tail}` : tail;
  }
}
