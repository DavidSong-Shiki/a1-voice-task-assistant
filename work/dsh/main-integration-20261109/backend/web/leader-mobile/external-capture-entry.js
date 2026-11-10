import{mountExternalCapture}from'./external-capture.js?v=recording-experience-v2';
import{createCaptureService}from'./pairing-service.js?v=recording-experience-v2';
import{mountRecorder}from'./recorder.js?v=recording-experience-v2';
const controller=mountExternalCapture(document.getElementById('capture-root'),{service:createCaptureService(),mountRecorder});window.addEventListener('pagehide',()=>controller.destroy(),{once:true});
