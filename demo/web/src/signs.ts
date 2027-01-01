/** Small signs over what needs something: a drop for water, a tick for ready to
 * pick, a sprout for a weed. The panel says the same in words. */
import * as THREE from "three";

const SIZE_PX = matchMedia("(max-width: 820px)").matches ? 24 : 30;
const MOST = 100;

export class Sign {
  readonly points: THREE.Points;
  private readonly at = new THREE.BufferAttribute(new Float32Array(MOST * 3), 3);

  constructor(paint: (pen: CanvasRenderingContext2D) => void, disc: string) {
    const canvas = Object.assign(document.createElement("canvas"), { width: 64, height: 64 });
    const pen = canvas.getContext("2d")!;
    pen.fillStyle = disc;
    pen.strokeStyle = "#ffffff";
    pen.lineWidth = 4;
    pen.beginPath();
    pen.arc(32, 32, 28, 0, 2 * Math.PI);
    pen.fill();
    pen.stroke();
    paint(pen);
    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace;
    const shape = new THREE.BufferGeometry().setAttribute("position", this.at);
    this.points = new THREE.Points(shape, new THREE.PointsMaterial({
      map, size: SIZE_PX, sizeAttenuation: false, transparent: true, depthTest: false, toneMapped: false, fog: false,
    }));
    this.points.frustumCulled = false;
    this.points.renderOrder = 1;
    this.show([]);
  }

  show(spots: THREE.Vector3[]) {
    spots.slice(0, MOST).forEach((spot, i) => this.at.setXYZ(i, spot.x, spot.y, spot.z));
    this.at.needsUpdate = true;
    this.points.geometry.setDrawRange(0, Math.min(spots.length, MOST));
    this.points.visible = spots.length > 0;
  }
}

export const thirstySign = () => new Sign((pen) => {
  pen.fillStyle = "#ffffff";
  pen.beginPath();
  pen.moveTo(32, 13);
  pen.bezierCurveTo(38, 23, 45, 30, 45, 38);
  pen.arc(32, 38, 13, 0, Math.PI);
  pen.bezierCurveTo(19, 30, 26, 23, 32, 13);
  pen.fill();
}, "#1769aa");

export const weedSign = () => new Sign((pen) => {
  pen.lineWidth = 5;
  pen.lineCap = "round";
  pen.beginPath();
  pen.moveTo(32, 49);
  pen.lineTo(32, 31);
  pen.stroke();
  pen.fillStyle = "#ffffff";
  for (const side of [-1, 1]) {
    pen.beginPath();
    pen.moveTo(32, 33);
    pen.bezierCurveTo(32 + side * 2, 20, 32 + side * 12, 16, 32 + side * 19, 17);
    pen.bezierCurveTo(32 + side * 18, 27, 32 + side * 12, 34, 32, 33);
    pen.fill();
  }
}, "#9a4a00");

export const ripeSign = () => new Sign((pen) => {
  pen.lineWidth = 7;
  pen.lineCap = pen.lineJoin = "round";
  pen.beginPath();
  pen.moveTo(20, 33);
  pen.lineTo(29, 42);
  pen.lineTo(45, 23);
  pen.stroke();
}, "#1f6b3b");
