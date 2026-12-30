import "@testing-library/jest-dom";
import { beforeEach } from "vitest";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

beforeEach(() => {
  useWorkbenchStore.getState().reset();
});

// JSDOM does not implement scrollIntoView
Element.prototype.scrollIntoView = () => {};

// Lightweight 2D canvas stub for @xterm/xterm color probes under JSDOM
if (typeof HTMLCanvasElement !== "undefined") {
  HTMLCanvasElement.prototype.getContext = (() => ({
    fillRect: () => {},
    clearRect: () => {},
    getImageData: () => ({ data: new Uint8ClampedArray(4) }),
    putImageData: () => {},
    createImageData: () => ({ data: new Uint8ClampedArray(4) }),
    setTransform: () => {},
    drawImage: () => {},
    save: () => {},
    restore: () => {},
    beginPath: () => {},
    moveTo: () => {},
    lineTo: () => {},
    closePath: () => {},
    stroke: () => {},
    translate: () => {},
    scale: () => {},
    rotate: () => {},
    arc: () => {},
    fill: () => {},
    measureText: () => ({ width: 8 }),
    transform: () => {},
    rect: () => {},
    clip: () => {},
    fillStyle: "",
    strokeStyle: "",
  })) as unknown as typeof HTMLCanvasElement.prototype.getContext;
}
