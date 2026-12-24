export function cameraConstraints(deviceId) {
  return {
    width: {ideal:1280},
    height: {ideal:720},
    ...(deviceId ? {deviceId:{ideal:deviceId}} : {facingMode:'user'}),
  };
}

// Keep the self-view separate from both the microphone and the avatar stream.
export function createCameraPreview(state, dom, notify, onChange) {
  const {candidateVideo:video, cameraPlaceholderOverlay:overlay, toggleCameraBtn:button} = dom;
  let current = null;
  let pending = false;
  let request = 0;

  function render() {
    state.isCameraEnabled = !!current;
    overlay.classList.toggle('hidden', !!current);
    button.textContent = pending ? 'Kamerayı iptal et' : current ? 'Kamerayı kapat' : 'Kamerayı aç';
  }

  function stop() {
    request++;
    pending = false;
    const old = current;
    current = null;
    if (old) {
      old.getTracks().forEach(track => track.stop());
      if (video.srcObject === old) video.srcObject = null;
    }
    render();
    if (old) onChange?.(false, video);
  }

  async function toggle() {
    if (pending || current) return stop();
    const id = ++request;
    pending = true;
    render();
    try {
      const camera = await navigator.mediaDevices.getUserMedia({
        audio:false, video:cameraConstraints(state.techCheckCameraId),
      });
      if (id !== request) {
        camera.getTracks().forEach(track => track.stop());
        return;
      }
      current = camera;
      const track = camera.getVideoTracks()[0];
      if (!track || track.readyState === 'ended') throw new Error('Camera unavailable');
      track.onended = () => {
        if (id !== request) return;
        stop();
        notify('Kamera bağlantısı kesildi. Sesli görüşme devam ediyor.', 'warning');
      };
      video.muted = true;
      video.srcObject = camera;
      pending = false;
      render();
      await video.play();
      if (id === request && current === camera) onChange?.(true, video);
    } catch (error) {
      if (id !== request) return;
      stop();
      const message = error.name === 'NotAllowedError'
        ? 'Kamera izni verilmedi. Tarayıcıdan izin verip “Kamerayı aç” düğmesini kullanabilirsiniz.'
        : 'Kamera açılamadı. Cihazı kontrol edip “Kamerayı aç” düğmesiyle tekrar deneyebilirsiniz.';
      notify(message + ' Sesli görüşme devam ediyor.', 'warning', 7000);
    }
  }

  return {toggle, stop};
}
