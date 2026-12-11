/* ------------------------------------------------------------------ compare metrics: PSNR / SSIM / difference heat map (all in the browser) */
const MET = new Map();
function loadImg(url) { return new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = () => rej(new Error("image load failed")); i.src = url; }); }
const MET_UNAVAIL = { psnr: NaN, ssim: NaN, mad: NaN, heat: null, w: 0, h: 0 };      // one side could not be decoded here
// Both frames are scaled to B's size (capped at 960 wide), so a smaller source is plainly upscaled by the browser first.
// If either picture cannot be decoded (a huge or odd-colour-space frame, a file deleted meanwhile), the metrics are
// reported as unavailable instead of rejecting: the compare view then still shows the pictures and says why.
async function metricsFor(A, B) {
  const key = A.img + "|" + B.img;
  if (MET.has(key)) return MET.get(key);
  const job = (async () => {
    if (!A.img || !B.img) return MET_UNAVAIL;
    let ia, ib;
    try { [ia, ib] = await Promise.all([loadImg(A.img), loadImg(B.img)]); } catch { return MET_UNAVAIL; }
    if (!ia.naturalWidth || !ib.naturalWidth) return MET_UNAVAIL;
    const k = Math.min(1, 960 / ib.naturalWidth), w = Math.max(8, Math.round(ib.naturalWidth * k)), h = Math.max(8, Math.round(ib.naturalHeight * k));
    const grab = im => { const c = document.createElement("canvas"); c.width = w; c.height = h; const x = c.getContext("2d", { willReadFrequently: true }); x.imageSmoothingEnabled = true; x.imageSmoothingQuality = "high"; x.drawImage(im, 0, 0, w, h); return x.getImageData(0, 0, w, h).data; };
    const da = grab(ia), db = grab(ib), n = w * h, ya = new Float32Array(n), yb = new Float32Array(n);
    for (let i = 0, j = 0; i < n; i++, j += 4) { ya[i] = 0.299 * da[j] + 0.587 * da[j + 1] + 0.114 * da[j + 2]; yb[i] = 0.299 * db[j] + 0.587 * db[j + 1] + 0.114 * db[j + 2]; }
    let se = 0, ad = 0;
    const heat = document.createElement("canvas"); heat.width = w; heat.height = h; const hx = heat.getContext("2d"), hd = hx.createImageData(w, h);
    for (let i = 0; i < n; i++) {
      const d = ya[i] - yb[i], a = Math.abs(d); se += d * d; ad += a;
      const t = Math.min(1, a * 4 / 255), o = i * 4;      // 4x amplified: dark = identical, blue → cyan → yellow → red = bigger difference
      const r = t < 0.5 ? 0 : (t - 0.5) * 2, g = t < 0.5 ? t * 2 : 1 - (t - 0.5) * 1.2, b = t < 0.5 ? 0.35 + t * 1.3 : 1 - (t - 0.5) * 2.2;
      hd.data[o] = 255 * Math.max(0, Math.min(1, r)) * (t < 0.02 ? 0 : 1); hd.data[o + 1] = 255 * Math.max(0, Math.min(1, g)) * (t < 0.02 ? 0 : 1); hd.data[o + 2] = (t < 0.02 ? 12 : 255 * Math.max(0, Math.min(1, b))); hd.data[o + 3] = 255;
    }
    hx.putImageData(hd, 0, 0);
    const mse = se / n, psnr = mse === 0 ? Infinity : 10 * Math.log10(255 * 255 / mse);
    const C1 = (0.01 * 255) ** 2, C2 = (0.03 * 255) ** 2, W = 8, S = 4; let ss = 0, cnt = 0;
    for (let y = 0; y + W <= h; y += S) for (let x = 0; x + W <= w; x += S) {
      let ma = 0, mb = 0, saa = 0, sbb = 0, sab = 0;
      for (let yy = 0; yy < W; yy++) { let o = (y + yy) * w + x; for (let xx = 0; xx < W; xx++, o++) { const p = ya[o], q = yb[o]; ma += p; mb += q; saa += p * p; sbb += q * q; sab += p * q; } }
      const N = W * W; ma /= N; mb /= N; const va = saa / N - ma * ma, vb = sbb / N - mb * mb, cv = sab / N - ma * mb;
      ss += ((2 * ma * mb + C1) * (2 * cv + C2)) / ((ma * ma + mb * mb + C1) * (va + vb + C2)); cnt++;
    }
    return { psnr, ssim: cnt ? ss / cnt : 1, mad: ad / n, heat, w, h };
  })();
  MET.set(key, job); job.catch(() => MET.delete(key));
  if (MET.size > 40) MET.delete(MET.keys().next().value);
  return job;
}
function metricsText(m) { return m && m.heat ? `PSNR ${isFinite(m.psnr) ? m.psnr.toFixed(2) + " dB" : "∞ (identical)"} · SSIM ${m.ssim.toFixed(4)} · mean Δ ${m.mad.toFixed(2)}/255` : "metrics unavailable (a picture could not be loaded)"; }
