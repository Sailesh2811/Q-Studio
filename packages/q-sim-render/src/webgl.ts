/**
 * The `webgl2-1bit` renderer (PLAN.md §14): the rules of `raster.ts` in a
 * fragment shader, integer for integer, so its output equals the CPU
 * reference's pixel for pixel.
 *
 * 1. One pass draws the isometric blocks and the field into an offscreen
 *    framebuffer at the internal resolution (default 320 x 180). Cells and
 *    levels are R8UI textures read with texelFetch (exact, never filtered).
 * 2. In the same pass each pixel's level is compared with the static
 *    screen-space Bayer threshold (8 x 8, from the bits of x and y): the
 *    output is ink or paper only. The Precision view takes the level as a grey.
 * 3. The framebuffer is blitted to the canvas with NEAREST at an integer
 *    factor (the canvas is a whole multiple of the internal size).
 *
 * Overlays (tracers, probes, the divider) come from the same CPU mask as the
 * reference (an R8UI texture), and colours from the same tone LUT.
 *
 * The isometric 3D view (Phase 2.1, `volume.ts`) is a second program: the voxel
 * mask is an R8UI 3D texture and the cut plane's levels an R8UI 2D texture; the
 * shader marches each pixel's ray down the volume with the same integer rules.
 * The orbit camera (`orbit.ts`, any yaw and pitch) is a third program on the
 * same textures: its camera basis is whole numbers computed on the CPU, so the
 * shader's integer ray samples equal the CPU reference's.
 */

import { RenderState } from "./cpu";
import { FP, layoutOrbit, MAX_ORBIT_STEPS } from "./orbit";
import { MAX_VOLUME_HEIGHT, type VolumeModel } from "./volume";
import type {
  FieldFrame,
  Overlay,
  Pick,
  Renderer,
  RenderOptions,
  ScaleSpec,
  SceneModel,
  Theme,
  View,
} from "./types";

const VERT = `#version 300 es
in vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }
`;

const FRAG = `#version 300 es
precision highp float;
precision highp int;
precision highp usampler2D;
uniform usampler2D uCells;
uniform usampler2D uLevelsA;
uniform usampler2D uLevelsB;
uniform usampler2D uMask;
uniform sampler2D uLut;
uniform ivec2 uSize;
uniform int uOx, uOy, uNum, uDen, uH, uNX, uNY, uGnx, uGny, uRot, uMode, uHasA, uHasB, uDivider;
out vec4 outColor;

ivec2 toData(int a, int b) {
  if (uRot == 0) return ivec2(a, uGny - 1 - b);
  if (uRot == 1) return ivec2(uGnx - 1 - b, uGny - 1 - a);
  if (uRot == 2) return ivec2(uGnx - 1 - a, b);
  return ivec2(b, a);
}
bool isBlock(int a, int b) {
  if (a < 0 || b < 0 || a >= uNX || b >= uNY) return false;
  return texelFetch(uCells, toData(a, b), 0).r != 0u;
}
int cellIndex(int n) { return n < 0 ? -1 : (n * uDen) / (4 * uNum); }
int bayer8(int x, int y) {
  int xi = x & 7;
  int yi = y & 7;
  int xy = xi ^ yi;
  int v = 0;
  for (int b = 0; b < 3; b++) {
    int sh = 2 * (2 - b);
    v |= ((xy >> b) & 1) << (sh + 1);
    v |= ((yi >> b) & 1) << sh;
  }
  return v;
}
bool topOutline(int n, int m, int a, int b) {
  if (uNum < 2 * uDen) return false;
  int q = 4 * uNum;
  int band = 4 * uDen;
  int rn = (n * uDen) % q;
  int rm = (m * uDen) % q;
  return (rn < band && !isBlock(a - 1, b)) || (rn >= q - band && !isBlock(a + 1, b)) ||
         (rm < band && !isBlock(a, b - 1)) || (rm >= q - band && !isBlock(a, b + 1));
}
int levelAt(usampler2D tex, int a, int b) { return int(texelFetch(tex, toData(a, b), 0).r); }

void main() {
  int px = int(gl_FragCoord.x);
  int py = uSize.y - 1 - int(gl_FragCoord.y);
  int A = 2 * (px - uOx) + 1;
  int B0 = 2 * (py - uOy) + 1;
  int t = 0;
  bool hit = false;
  if (uH > 0) {
    int pa = 0;
    for (int z = uH; z >= 0; z--) {
      int B = B0 + 2 * z;
      int n = A + 2 * B;
      int m = 2 * B - A;
      int a = cellIndex(n);
      int b = cellIndex(m);
      if (isBlock(a, b)) {
        hit = true;
        if (z == uH) t = (topOutline(n, m, a, b) || (px + 2 * py) % 6 == 0) ? 255 : 0;
        else if (pa > a) t = 255;
        else t = (px % 2 == 0) ? 255 : 0;
        break;
      }
      pa = a;
    }
  }
  if (!hit) {
    int n = A + 2 * B0;
    int m = 2 * B0 - A;
    int a = cellIndex(n);
    int b = cellIndex(m);
    bool inGrid = a >= 0 && b >= 0 && a < uNX && b < uNY;
    if (!inGrid) t = 0;
    else if (isBlock(a, b)) t = (px + 2 * py) % 6 == 0 ? 255 : 0;
    else {
      int top = 4 * uNum;
      bool rim = n < 4 || m < 4 || n * uDen >= top * uNX - 4 * uDen || m * uDen >= top * uNY - 4 * uDen;
      if (rim) t = 255;
      else {
        bool useB = uHasB == 1 && px >= uDivider;
        if (!useB && uHasA == 0) t = 0;
        else {
          int level = useB ? levelAt(uLevelsB, a, b) : levelAt(uLevelsA, a, b);
          if (uMode == 1) t = level;
          else t = (2 * level * 64 > (2 * bayer8(px, py) + 1) * 255) ? 255 : 0;
        }
      }
    }
  }
  uint mk = texelFetch(uMask, ivec2(px, py), 0).r;
  if (mk == 3u) t = 255;
  else if (mk == 2u) t = 0;
  else if (mk == 1u) t = t < 128 ? 255 : 0;
  outColor = texelFetch(uLut, ivec2(t, 0), 0);
}
`;

const FRAG3D = `#version 300 es
precision highp float;
precision highp int;
precision highp usampler2D;
precision highp usampler3D;
uniform usampler3D uVox;
uniform usampler2D uPlane;
uniform sampler2D uLut;
uniform ivec2 uSize;
uniform int uOx, uOy, uS, uNA, uNB, uLayers, uGnx, uGnz, uRot, uStep, uNx, uNy, uNz;
uniform int uAxis, uLayer, uMode, uHasPlane;
uniform ivec3 uSign;
out vec4 outColor;

ivec2 toData(int a, int b) {
  if (uRot == 0) return ivec2(a, uGnz - 1 - b);
  if (uRot == 1) return ivec2(uGnx - 1 - b, uGnz - 1 - a);
  if (uRot == 2) return ivec2(uGnx - 1 - a, b);
  return ivec2(b, a);
}
int bayer8(int x, int y) {
  int xi = x & 7;
  int yi = y & 7;
  int xy = xi ^ yi;
  int v = 0;
  for (int b = 0; b < 3; b++) {
    int sh = 2 * (2 - b);
    v |= ((xy >> b) & 1) << (sh + 1);
    v |= ((yi >> b) & 1) << sh;
  }
  return v;
}
ivec3 dataOf(int a, int b, int c) {
  ivec2 d = toData(a, b);
  return ivec3(d.x * uStep, c * uStep, d.y * uStep);
}
// 0 clear, 1 solid, 2 field (the cut plane's fluid voxels)
int state(int a, int b, int c) {
  if (a < 0 || b < 0 || c < 0 || a >= uNA || b >= uNB || c >= uLayers) return 0;
  ivec3 d = dataOf(a, b, c);
  if (d.x >= uNx || d.y >= uNy || d.z >= uNz) return 0;
  int coord = (uAxis == 0 ? d.x : uAxis == 1 ? d.y : d.z) / uStep;
  int sg = uAxis == 0 ? uSign.x : uAxis == 1 ? uSign.y : uSign.z;
  int plane = uLayer / uStep;
  if ((coord - plane) * sg > 0) return 0;
  if (texelFetch(uVox, d, 0).r != 0u) return 1;
  return coord == plane ? 2 : 0;
}
int planeIndex(ivec3 d) {
  if (uAxis == 2) return d.y * uNx + d.x;
  if (uAxis == 1) return d.z * uNx + d.x;
  return d.z * uNy + d.y;
}

void main() {
  int px = int(gl_FragCoord.x);
  int py = uSize.y - 1 - int(gl_FragCoord.y);
  int A = 2 * (px - uOx) + 1;
  int B0 = 2 * (py - uOy) + 1;
  int q = 4 * uS;
  int t = 0;
  int pa = -2147483647;
  int pb = -2147483647;
  bool first = true;
  int ztop = uLayers * uS;
  for (int it = 0; it <= ${MAX_VOLUME_HEIGHT}; it++) {
    int z = ztop - it;
    if (z <= 0) break;
    int B = B0 + 2 * z;
    int n = A + 2 * B;
    int m = 2 * B - A;
    int a = n < 0 ? -1 : n / q;
    int b = m < 0 ? -1 : m / q;
    int c = (z - 1) / uS;
    int st = state(a, b, c);
    if (st != 0) {
      bool top = z == (c + 1) * uS && (first || (pa == a && pb == b));
      bool right = !first && pa > a;
      if (st == 2) {
        if (uHasPlane == 0) t = 0;
        else {
          ivec3 d = dataOf(a, b, c);
          int w = uAxis == 2 ? uNx : uAxis == 1 ? uNx : uNy;
          int idx = planeIndex(d);
          int level = int(texelFetch(uPlane, ivec2(idx % w, idx / w), 0).r);
          if (uMode == 1) t = level;
          else t = (2 * level * 64 > (2 * bayer8(px, py) + 1) * 255) ? 255 : 0;
        }
      } else if (top) t = (px + 2 * py) % 6 == 0 ? 255 : 0;
      else if (right) t = 255;
      else t = (px % 2 == 0) ? 255 : 0;
      break;
    }
    pa = a;
    pb = b;
    first = false;
  }
  outColor = texelFetch(uLut, ivec2(t, 0), 0);
}
`;

const UNIFORMS3D = [
  "uVox",
  "uPlane",
  "uLut",
  "uSize",
  "uOx",
  "uOy",
  "uS",
  "uNA",
  "uNB",
  "uLayers",
  "uGnx",
  "uGnz",
  "uRot",
  "uStep",
  "uNx",
  "uNy",
  "uNz",
  "uAxis",
  "uLayer",
  "uMode",
  "uHasPlane",
  "uSign",
] as const;

/** The orbit camera (`orbit.ts`): the same integer ray samples, entry faces and tones as `classifyOrbit`. */
const FRAG_ORBIT = `#version 300 es
precision highp float;
precision highp int;
precision highp usampler2D;
precision highp usampler3D;
uniform usampler3D uVox;
uniform usampler2D uPlane;
uniform sampler2D uLut;
uniform ivec2 uSize;
uniform ivec3 uO0, uR, uU, uD, uFace, uSign, uN;
uniform int uAxis, uLayer, uMode, uHasPlane;
out vec4 outColor;

int bayer8(int x, int y) {
  int xi = x & 7;
  int yi = y & 7;
  int xy = xi ^ yi;
  int v = 0;
  for (int b = 0; b < 3; b++) {
    int sh = 2 * (2 - b);
    v |= ((xy >> b) & 1) << (sh + 1);
    v |= ((yi >> b) & 1) << sh;
  }
  return v;
}
// ceil(a / b) for a >= 0, b > 0
int ceilDiv(int a, int b) { return (a + b - 1) / b; }
int planeIndex(ivec3 d) {
  if (uAxis == 2) return d.y * uN.x + d.x;
  if (uAxis == 1) return d.z * uN.x + d.x;
  return d.z * uN.y + d.y;
}

void main() {
  int px = int(gl_FragCoord.x);
  int py = uSize.y - 1 - int(gl_FragCoord.y);
  ivec3 o = uO0 + px * uR + py * uU;
  int tIn = 0;
  int tOut = 1 << 30;
  int entry = 1;
  bool miss = false;
  for (int a = 0; a < 3; a++) {
    int d = uD[a];
    int hi = uN[a] * ${FP} - 1;
    int oa = o[a];
    int lo = 0;
    int up = 1 << 30;
    if (d == 0) {
      if (oa < 0 || oa > hi) miss = true;
      continue;
    }
    if (d > 0) {
      if (oa > hi) { miss = true; continue; }
      lo = oa < 0 ? ceilDiv(-oa, d) : 0;
      up = (hi - oa) / d;
    } else {
      if (oa < 0) { miss = true; continue; }
      lo = oa > hi ? ceilDiv(oa - hi, -d) : 0;
      up = oa / (-d);
    }
    if (lo > tIn) { tIn = lo; entry = a; }
    if (up < tOut) tOut = up;
  }
  int t = 0;
  if (!miss && tIn <= tOut) {
    int last = min(tOut, tIn + ${MAX_ORBIT_STEPS} - 1);
    ivec3 prev = ivec3(-1);
    bool first = true;
    for (int it = 0; it < ${MAX_ORBIT_STEPS}; it++) {
      int s = tIn + it;
      if (s > last) break;
      ivec3 p = o + s * uD;
      ivec3 v = p / ${FP};
      int axis = entry;
      if (!first) {
        if (v == prev) continue;
        int best = -1;
        int bestPast = 0;
        int bestD = 1;
        for (int a = 0; a < 3; a++) {
          if (v[a] == prev[a]) continue;
          int d = abs(uD[a]);
          int past = uD[a] > 0 ? p[a] - v[a] * ${FP} : (v[a] + 1) * ${FP} - 1 - p[a];
          if (best < 0 || past * bestD < bestPast * d) { best = a; bestPast = past; bestD = d; }
        }
        axis = best;
      }
      first = false;
      prev = v;
      int coord = v[uAxis];
      int sg = uSign[uAxis];
      if ((coord - uLayer) * sg > 0) continue;
      int st = 0;
      if (texelFetch(uVox, v, 0).r != 0u) st = 1;
      else if (coord == uLayer) st = 2;
      if (st == 0) continue;
      if (st == 2) {
        if (uHasPlane == 0) t = 0;
        else {
          int w = uAxis == 1 ? uN.x : uAxis == 2 ? uN.x : uN.y;
          int idx = planeIndex(v);
          int level = int(texelFetch(uPlane, ivec2(idx % w, idx / w), 0).r);
          if (uMode == 1) t = level;
          else t = (2 * level * 64 > (2 * bayer8(px, py) + 1) * 255) ? 255 : 0;
        }
      } else {
        int f = uFace[axis];
        if (f == 0) t = (px + 2 * py) % 6 == 0 ? 255 : 0;
        else if (f == 1) t = 255;
        else t = (px % 2 == 0) ? 255 : 0;
      }
      break;
    }
  }
  outColor = texelFetch(uLut, ivec2(t, 0), 0);
}
`;

const UNIFORMS_ORBIT = [
  "uVox",
  "uPlane",
  "uLut",
  "uSize",
  "uO0",
  "uR",
  "uU",
  "uD",
  "uFace",
  "uSign",
  "uN",
  "uAxis",
  "uLayer",
  "uMode",
  "uHasPlane",
] as const;

export class WebGLUnavailable extends Error {}

function compile(
  gl: WebGL2RenderingContext,
  type: number,
  src: string,
): WebGLShader {
  const sh = gl.createShader(type);
  if (!sh) throw new WebGLUnavailable("could not create a shader");
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(sh);
    gl.deleteShader(sh);
    throw new WebGLUnavailable(`shader did not compile: ${log}`);
  }
  return sh;
}

const UNIFORMS = [
  "uSize",
  "uOx",
  "uOy",
  "uNum",
  "uDen",
  "uH",
  "uNX",
  "uNY",
  "uGnx",
  "uGny",
  "uRot",
  "uMode",
  "uHasA",
  "uHasB",
  "uDivider",
  "uCells",
  "uLevelsA",
  "uLevelsB",
  "uMask",
  "uLut",
] as const;

export class WebGLRenderer implements Renderer {
  readonly kind = "webgl2-1bit" as const;
  readonly state = new RenderState();
  private gl: WebGL2RenderingContext | null = null;
  private prog: WebGLProgram | null = null;
  private loc = {} as Record<
    (typeof UNIFORMS)[number],
    WebGLUniformLocation | null
  >;
  private tex: Record<
    "cells" | "a" | "b" | "mask" | "lut",
    WebGLTexture | null
  > = { cells: null, a: null, b: null, mask: null, lut: null };
  private fbo: WebGLFramebuffer | null = null;
  private color: WebGLTexture | null = null;
  private vao: WebGLVertexArrayObject | null = null;
  private buf: WebGLBuffer | null = null;
  private dirty = { cells: true, a: true, b: true, lut: true };
  private prog3: WebGLProgram | null = null;
  private loc3 = {} as Record<
    (typeof UNIFORMS3D)[number],
    WebGLUniformLocation | null
  >;
  private progOrbit: WebGLProgram | null = null;
  private locOrbit = {} as Record<
    (typeof UNIFORMS_ORBIT)[number],
    WebGLUniformLocation | null
  >;
  private vox: WebGLTexture | null = null;
  private plane: WebGLTexture | null = null;
  private dirty3 = { vox: true, plane: true };

  init(
    target: HTMLCanvasElement | OffscreenCanvas,
    opts: RenderOptions = {},
  ): void {
    this.state.options(opts);
    const gl = target.getContext("webgl2", {
      antialias: false,
      depth: false,
      stencil: false,
      alpha: false,
      premultipliedAlpha: false,
      preserveDrawingBuffer: false,
    }) as WebGL2RenderingContext | null;
    if (!gl)
      throw new WebGLUnavailable("WebGL2 is not available in this browser");
    this.gl = gl;
    target.width = this.state.width * this.state.upscale;
    target.height = this.state.height * this.state.upscale;
    const prog = gl.createProgram();
    if (!prog) throw new WebGLUnavailable("could not create a program");
    gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.bindAttribLocation(prog, 0, "aPos");
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS))
      throw new WebGLUnavailable(
        `program did not link: ${gl.getProgramInfoLog(prog)}`,
      );
    this.prog = prog;
    for (const u of UNIFORMS) this.loc[u] = gl.getUniformLocation(prog, u);
    const prog3 = gl.createProgram();
    if (!prog3) throw new WebGLUnavailable("could not create a program");
    gl.attachShader(prog3, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog3, compile(gl, gl.FRAGMENT_SHADER, FRAG3D));
    gl.bindAttribLocation(prog3, 0, "aPos");
    gl.linkProgram(prog3);
    if (!gl.getProgramParameter(prog3, gl.LINK_STATUS))
      throw new WebGLUnavailable(
        `3D program did not link: ${gl.getProgramInfoLog(prog3)}`,
      );
    this.prog3 = prog3;
    for (const u of UNIFORMS3D) this.loc3[u] = gl.getUniformLocation(prog3, u);
    const progOrbit = gl.createProgram();
    if (!progOrbit) throw new WebGLUnavailable("could not create a program");
    gl.attachShader(progOrbit, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(progOrbit, compile(gl, gl.FRAGMENT_SHADER, FRAG_ORBIT));
    gl.bindAttribLocation(progOrbit, 0, "aPos");
    gl.linkProgram(progOrbit);
    if (!gl.getProgramParameter(progOrbit, gl.LINK_STATUS))
      throw new WebGLUnavailable(
        `orbit program did not link: ${gl.getProgramInfoLog(progOrbit)}`,
      );
    this.progOrbit = progOrbit;
    for (const u of UNIFORMS_ORBIT)
      this.locOrbit[u] = gl.getUniformLocation(progOrbit, u);
    this.vox = gl.createTexture();
    this.plane = gl.createTexture();
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    this.buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW,
    );
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    for (const k of ["cells", "a", "b", "mask", "lut"] as const)
      this.tex[k] = gl.createTexture();
    this.color = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, this.color);
    gl.texStorage2D(
      gl.TEXTURE_2D,
      1,
      gl.RGBA8,
      this.state.width,
      this.state.height,
    );
    this.fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo);
    gl.framebufferTexture2D(
      gl.FRAMEBUFFER,
      gl.COLOR_ATTACHMENT0,
      gl.TEXTURE_2D,
      this.color,
      0,
    );
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE)
      throw new WebGLUnavailable("the offscreen framebuffer is incomplete");
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  setScene(scene: SceneModel): void {
    this.state.setScene(scene);
    this.dirty.cells = true;
    this.dirty.a = true;
    this.dirty.b = true;
  }
  setField(frame: FieldFrame | null, scale: ScaleSpec): void {
    this.state.setField(frame, scale);
    this.dirty.a = true;
    this.dirty3.plane = true;
  }
  setVolume(v: VolumeModel | null): void {
    this.state.setVolume(v);
    this.dirty3 = { vox: true, plane: true };
  }
  setTracers(tracers: Float32Array): void {
    this.state.tracers = tracers;
  }
  setTheme(t: Theme): void {
    this.state.setTheme(t);
    this.dirty.lut = true;
  }
  setView(v: View): void {
    this.state.view = v;
  }
  setOverlay(o: Overlay): void {
    this.state.setOverlay(o);
    this.dirty.b = true;
  }

  private upload(
    tex: WebGLTexture | null,
    w: number,
    h: number,
    data: Uint8Array,
    integer: boolean,
  ): void {
    const gl = this.gl;
    if (!gl) return;
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    if (integer)
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.R8UI,
        w,
        h,
        0,
        gl.RED_INTEGER,
        gl.UNSIGNED_BYTE,
        data,
      );
    else
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA8,
        w,
        h,
        0,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        data,
      );
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  }

  private render3d(): void {
    const gl = this.gl;
    const st = this.state;
    const v = st.volume;
    const L = st.view.orbit ? null : st.layout3();
    if (!gl || !this.prog3 || !this.progOrbit || !v) return;
    if (!L && !st.view.orbit) return;
    if (this.dirty3.vox) {
      gl.bindTexture(gl.TEXTURE_3D, this.vox);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.texImage3D(
        gl.TEXTURE_3D,
        0,
        gl.R8UI,
        v.nx,
        v.ny,
        v.nz,
        0,
        gl.RED_INTEGER,
        gl.UNSIGNED_BYTE,
        v.cells,
      );
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    }
    if (this.dirty3.plane) {
      const w = v.cut.axis === "x" ? v.ny : v.nx;
      const h = v.cut.axis === "z" ? v.ny : v.nz;
      const lv = st.levelsA;
      this.upload(
        this.plane,
        lv ? w : 1,
        lv ? h : 1,
        lv ?? new Uint8Array(1),
        true,
      );
    }
    if (this.dirty.lut) this.upload(this.tex.lut, 256, 1, st.lut, false);
    this.dirty.lut = false;
    this.dirty3 = { vox: false, plane: false };
    if (st.view.orbit) {
      this.drawOrbit(v);
      return;
    }
    if (!L) return;
    gl.useProgram(this.prog3);
    gl.bindVertexArray(this.vao);
    const u = this.loc3;
    gl.uniform2i(u.uSize, st.width, st.height);
    const ints: [(typeof UNIFORMS3D)[number], number][] = [
      ["uOx", L.ox],
      ["uOy", L.oy],
      ["uS", L.s],
      ["uNA", L.NA],
      ["uNB", L.NB],
      ["uLayers", L.layers],
      ["uGnx", L.gnx],
      ["uGnz", L.gnz],
      ["uRot", L.rotation],
      ["uStep", L.step],
      ["uNx", v.nx],
      ["uNy", v.ny],
      ["uNz", v.nz],
      ["uAxis", v.cut.axis === "x" ? 0 : v.cut.axis === "y" ? 1 : 2],
      ["uLayer", v.cut.layer],
      ["uMode", st.overlay.mode === "precision" ? 1 : 0],
      ["uHasPlane", st.levelsA ? 1 : 0],
    ];
    for (const [name, value] of ints) gl.uniform1i(u[name], value);
    gl.uniform3i(u.uSign, L.sign[0], L.sign[1], L.sign[2]);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_3D, this.vox);
    gl.uniform1i(u.uVox, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.plane);
    gl.uniform1i(u.uPlane, 1);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, this.tex.lut);
    gl.uniform1i(u.uLut, 2);
    this.drawAndBlit();
  }

  private drawOrbit(v: VolumeModel): void {
    const gl = this.gl;
    const st = this.state;
    const orbit = st.view.orbit;
    if (!gl || !this.progOrbit || !orbit) return;
    const L = layoutOrbit(v.nx, v.ny, v.nz, st.width, st.height, {
      ...st.view,
      orbit,
    });
    gl.useProgram(this.progOrbit);
    gl.bindVertexArray(this.vao);
    const u = this.locOrbit;
    gl.uniform2i(u.uSize, st.width, st.height);
    gl.uniform3i(u.uO0, ...L.O0);
    gl.uniform3i(u.uR, ...L.R);
    gl.uniform3i(u.uU, ...L.U);
    gl.uniform3i(u.uD, ...L.D);
    gl.uniform3i(u.uFace, ...L.face);
    gl.uniform3i(u.uSign, ...L.sign);
    gl.uniform3i(u.uN, v.nx, v.ny, v.nz);
    gl.uniform1i(u.uAxis, v.cut.axis === "x" ? 0 : v.cut.axis === "y" ? 1 : 2);
    gl.uniform1i(u.uLayer, v.cut.layer);
    gl.uniform1i(u.uMode, st.overlay.mode === "precision" ? 1 : 0);
    gl.uniform1i(u.uHasPlane, st.levelsA ? 1 : 0);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_3D, this.vox);
    gl.uniform1i(u.uVox, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.plane);
    gl.uniform1i(u.uPlane, 1);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, this.tex.lut);
    gl.uniform1i(u.uLut, 2);
    this.drawAndBlit();
  }

  private drawAndBlit(): void {
    const gl = this.gl;
    const st = this.state;
    if (!gl) return;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo);
    gl.viewport(0, 0, st.width, st.height);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, this.fbo);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, null);
    const k = st.upscale;
    gl.blitFramebuffer(
      0,
      0,
      st.width,
      st.height,
      0,
      0,
      st.width * k,
      st.height * k,
      gl.COLOR_BUFFER_BIT,
      gl.NEAREST,
    );
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  render(): void {
    if (this.state.volume) {
      this.render3d();
      return;
    }
    const gl = this.gl;
    const st = this.state;
    const L = st.layout();
    if (!gl || !this.prog) return;
    const scene = st.scene;
    const nx = scene?.nx ?? 1;
    const ny = scene?.ny ?? 1;
    const one = new Uint8Array(1);
    if (this.dirty.cells)
      this.upload(this.tex.cells, nx, ny, scene ? scene.cells : one, true);
    if (this.dirty.a)
      this.upload(
        this.tex.a,
        st.levelsA ? nx : 1,
        st.levelsA ? ny : 1,
        st.levelsA ?? one,
        true,
      );
    if (this.dirty.b)
      this.upload(
        this.tex.b,
        st.levelsB ? nx : 1,
        st.levelsB ? ny : 1,
        st.levelsB ?? one,
        true,
      );
    if (this.dirty.lut) this.upload(this.tex.lut, 256, 1, st.lut, false);
    this.dirty = { cells: false, a: false, b: false, lut: false };
    const mask = L ? st.mask(L) : new Uint8Array(st.width * st.height);
    this.upload(this.tex.mask, st.width, st.height, mask, true);

    gl.useProgram(this.prog);
    gl.bindVertexArray(this.vao);
    const u = this.loc;
    gl.uniform2i(u.uSize, st.width, st.height);
    gl.uniform1i(u.uOx, L?.ox ?? 0);
    gl.uniform1i(u.uOy, L?.oy ?? 0);
    gl.uniform1i(u.uNum, L?.num ?? 1);
    gl.uniform1i(u.uDen, L?.den ?? 1);
    gl.uniform1i(u.uH, L?.h ?? 0);
    gl.uniform1i(u.uNX, L ? L.NX : 0);
    gl.uniform1i(u.uNY, L ? L.NY : 0);
    gl.uniform1i(u.uGnx, nx);
    gl.uniform1i(u.uGny, ny);
    gl.uniform1i(u.uRot, L?.rotation ?? 0);
    gl.uniform1i(u.uMode, st.overlay.mode === "precision" ? 1 : 0);
    gl.uniform1i(u.uHasA, st.levelsA ? 1 : 0);
    gl.uniform1i(u.uHasB, st.levelsB ? 1 : 0);
    gl.uniform1i(u.uDivider, st.overlay.divider);
    const units: [keyof typeof this.tex, (typeof UNIFORMS)[number]][] = [
      ["cells", "uCells"],
      ["a", "uLevelsA"],
      ["b", "uLevelsB"],
      ["mask", "uMask"],
      ["lut", "uLut"],
    ];
    units.forEach(([k, name], unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, this.tex[k]);
      gl.uniform1i(u[name], unit);
    });
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo);
    gl.viewport(0, 0, st.width, st.height);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, this.fbo);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, null);
    const k = st.upscale;
    gl.blitFramebuffer(
      0,
      0,
      st.width,
      st.height,
      0,
      0,
      st.width * k,
      st.height * k,
      gl.COLOR_BUFFER_BIT,
      gl.NEAREST,
    );
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  pick(px: number, py: number): Pick | null {
    return this.state.pick(px, py);
  }

  readRgba(): Uint8Array {
    const gl = this.gl;
    const st = this.state;
    const out = new Uint8Array(st.width * st.height * 4);
    if (!gl) return out;
    const px = new Uint8Array(out.length);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo);
    gl.readPixels(0, 0, st.width, st.height, gl.RGBA, gl.UNSIGNED_BYTE, px);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    const row = st.width * 4;
    for (let y = 0; y < st.height; y++)
      out.set(
        px.subarray((st.height - 1 - y) * row, (st.height - y) * row),
        y * row,
      );
    return out;
  }

  /** The offscreen image as bits (1 = ink), top row first. */
  readBits(): Uint8Array {
    const gl = this.gl;
    const st = this.state;
    const out = new Uint8Array(st.width * st.height);
    if (!gl) return out;
    const px = new Uint8Array(st.width * st.height * 4);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo);
    gl.readPixels(0, 0, st.width, st.height, gl.RGBA, gl.UNSIGNED_BYTE, px);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    const lut = st.lut;
    const dist = (p: number, t: number) =>
      Math.abs(px[p] - lut[t * 4]) +
      Math.abs(px[p + 1] - lut[t * 4 + 1]) +
      Math.abs(px[p + 2] - lut[t * 4 + 2]);
    for (let y = 0; y < st.height; y++) {
      const row = st.height - 1 - y; // GL rows are bottom-up
      for (let x = 0; x < st.width; x++) {
        const p = (row * st.width + x) * 4;
        out[y * st.width + x] = dist(p, 255) < dist(p, 0) ? 1 : 0;
      }
    }
    return out;
  }

  dispose(): void {
    const gl = this.gl;
    if (!gl) return;
    for (const t of Object.values(this.tex)) gl.deleteTexture(t);
    gl.deleteTexture(this.color);
    gl.deleteFramebuffer(this.fbo);
    gl.deleteBuffer(this.buf);
    gl.deleteVertexArray(this.vao);
    gl.deleteProgram(this.prog);
    gl.deleteProgram(this.prog3);
    gl.deleteProgram(this.progOrbit);
    gl.deleteTexture(this.vox);
    gl.deleteTexture(this.plane);
    this.gl = null;
    this.prog = null;
  }
}
