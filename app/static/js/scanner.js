/* Camera barcode scanning: native BarcodeDetector, else bundled ZXing. */

// ---------- Barcode scanner ----------

let stopScanner = null;
export function stopCamera() {
  if (stopScanner) { try { stopScanner(); } catch { /* already stopped */ } stopScanner = null; }
}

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
    const detector = formats.length ? new BarcodeDetector({ formats }) : new BarcodeDetector();
    const stream = await navigator.mediaDevices.getUserMedia(constraints);
    video.srcObject = stream;
    await video.play();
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
  const reader = zxingReader();
  const stream = await navigator.mediaDevices.getUserMedia(constraints);
  video.srcObject = stream;
  await video.play();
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
