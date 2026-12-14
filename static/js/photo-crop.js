/* The photo crop editor — drag to reposition, slider to zoom, and a square
   canvas crop that leaves the browser at 1080×1080.

   Shared by two hosts:
     · the scout's own upload on 我的個人檔案 (a local file via loadFile),
     · the leader's 調整相片 dialog in 審批 (a stored photo via loadUrl).

   loadUrl() asks for a CORS-clean image (crossOrigin=anonymous) so the
   canvas stays readable — Supabase Storage answers with `origin: *` and
   our own /uploads route is same-origin, so the crop never taints. A load
   failure surfaces through the fail callback instead of a blank stage. */
(function (root) {
  'use strict';

  function createPhotoCrop(opts) {
    var stage = opts.stage;
    var img = opts.img;
    var zoom = opts.zoom;
    if (!stage || !img || !zoom) return null;

    var natural = { w: 0, h: 0 };
    var k = 1, ox = 0, oy = 0, base = 1;
    var dragging = false, lastX = 0, lastY = 0;
    var objectUrl = null;

    function stageSize() { return stage.clientWidth || 240; }

    function clamp() {
      var s = stageSize();
      ox = Math.min(0, Math.max(s - natural.w * k, ox));
      oy = Math.min(0, Math.max(s - natural.h * k, oy));
    }

    function render() {
      if (!natural.w) return;
      clamp();
      img.style.width = natural.w + 'px';
      img.style.height = natural.h + 'px';
      img.style.transform = 'translate(' + ox + 'px, ' + oy + 'px) scale(' + k + ')';
    }

    function fit() {
      if (!natural.w) return;
      var s = stageSize();
      base = Math.max(s / natural.w, s / natural.h);
      k = base * (parseFloat(zoom.value) || 1);
      ox = (s - natural.w * k) / 2;
      oy = (s - natural.h * k) / 2;
      render();
    }

    function clear() {
      if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
      img.removeAttribute('src');
      img.style.transform = '';
      natural.w = natural.h = 0;
    }

    function _start(ok, fail) {
      return function () {
        natural.w = img.naturalWidth || 0;
        natural.h = img.naturalHeight || 0;
        if (!natural.w) { clear(); if (fail) fail(); return; }
        fit();
        if (ok) ok();
      };
    }

    function loadFile(file, ok, fail) {
      clear();
      if (!file) { if (fail) fail(); return; }
      objectUrl = URL.createObjectURL(file);
      zoom.value = '1';
      img.onload = _start(ok, fail);
      img.onerror = function () { clear(); if (fail) fail(); };
      img.src = objectUrl;
    }

    function loadUrl(url, ok, fail) {
      clear();
      if (!url) { if (fail) fail(); return; }
      zoom.value = '1';
      img.onload = _start(ok, fail);
      img.onerror = function () { clear(); if (fail) fail(); };
      /* keep the canvas untainted so cropBlob can read the pixels back */
      img.crossOrigin = 'anonymous';
      img.src = url;
    }

    zoom.addEventListener('input', function () {
      if (!natural.w) return;
      var s = stageSize();
      var cx = (s / 2 - ox) / k;      /* the image point under the centre */
      var cy = (s / 2 - oy) / k;
      k = base * (parseFloat(zoom.value) || 1);
      ox = s / 2 - cx * k;
      oy = s / 2 - cy * k;
      render();
    });

    stage.addEventListener('pointerdown', function (e) {
      if (!natural.w) return;
      dragging = true;
      lastX = e.clientX; lastY = e.clientY;
      try { stage.setPointerCapture(e.pointerId); } catch (err) { /* older browsers */ }
      stage.classList.add('is-dragging');
      e.preventDefault();
    });
    stage.addEventListener('pointermove', function (e) {
      if (!dragging) return;
      ox += e.clientX - lastX;
      oy += e.clientY - lastY;
      lastX = e.clientX; lastY = e.clientY;
      render();
    });
    ['pointerup', 'pointercancel'].forEach(function (evt) {
      stage.addEventListener(evt, function () {
        dragging = false;
        stage.classList.remove('is-dragging');
      });
    });

    function reset() { zoom.value = '1'; fit(); }

    function _canvas(w, h) {
      var canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      return canvas;
    }

    /* the framed square, exactly as the scout's upload sends it */
    function cropBlob() {
      var N = 1080;                   /* square, big enough for any card size */
      var s = stageSize();
      var f = N / s;
      var canvas = _canvas(N, N);
      var ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fff8e6';
      ctx.fillRect(0, 0, N, N);
      try {
        ctx.drawImage(img, ox * f, oy * f, natural.w * k * f, natural.h * k * f);
        return new Promise(function (resolve) {
          if (canvas.toBlob) canvas.toBlob(resolve, 'image/jpeg', 0.92);
          else resolve(null);
        });
      } catch (err) {
        return Promise.reject(err);   /* tainted canvas: the source refused CORS */
      }
    }

    /* the whole photo as picked, downscaled — stored beside the crop so a
       leader can re-open the framing later with pixels to spare */
    function sourceBlob() {
      if (!natural.w) return Promise.resolve(null);
      var MAX = 2160;
      var scale = Math.min(1, MAX / Math.max(natural.w, natural.h));
      var w = Math.max(1, Math.round(natural.w * scale));
      var h = Math.max(1, Math.round(natural.h * scale));
      var canvas = _canvas(w, h);
      var ctx = canvas.getContext('2d');
      try {
        ctx.drawImage(img, 0, 0, w, h);
        return new Promise(function (resolve) {
          if (canvas.toBlob) canvas.toBlob(function (blob) { resolve(blob); }, 'image/jpeg', 0.9);
          else resolve(null);
        });
      } catch (err) {
        return Promise.resolve(null); /* the source is a bonus — never block the upload */
      }
    }

    function isReady() { return !!natural.w; }

    return { loadFile: loadFile, loadUrl: loadUrl, clear: clear, reset: reset,
             cropBlob: cropBlob, sourceBlob: sourceBlob, isReady: isReady };
  }

  root.PhotoCrop = { create: createPhotoCrop };
})(window);
