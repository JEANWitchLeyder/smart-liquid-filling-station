import React, {Component, useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {Canvas, useFrame, useThree} from '@react-three/fiber';
import {PMREMGenerator} from 'three';
import {RoomEnvironment} from 'three/addons/environments/RoomEnvironment.js';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {buildStation, disposeStation} from './machine.js';
import {GEOMETRY, SIDES, UNIT_CM, flowSample, liquidHeight} from './data.js';

const unavailable = (
  <div className="comparison-no-webgl" role="status">
    3D rendering is unavailable. Sensor readings and charts remain available.
  </div>
);
class WebGLBoundary extends Component {
  state = {failed: false};
  static getDerivedStateFromError() {
    return {failed: true};
  }
  render() {
    return this.state.failed ? unavailable : this.props.children;
  }
}

function Camera({reset}) {
  const {camera, gl, size, invalidate} = useThree();
  useLayoutEffect(() => {
    const controls = new OrbitControls(camera, gl.domElement);
    const scale = Math.min(size.height / 7.4, size.width / (reset.pair ? 11 : 5.24));
    camera.position.set(3.2, 3.6, 14);
    camera.zoom = scale;
    controls.minZoom = 0.72 * scale;
    controls.maxZoom = 2.3 * scale;
    controls.enablePan = false;
    controls.minPolarAngle = 0.45;
    controls.maxPolarAngle = 1.61;
    controls.update();
    camera.updateProjectionMatrix();
    controls.addEventListener('change', invalidate);
    invalidate();
    return () => {
      controls.removeEventListener('change', invalidate);
      controls.dispose();
    };
  }, [camera, gl, size.width, size.height, reset, invalidate]);
  return null;
}

function FillingStation3D({template, station, offset, bottle = GEOMETRY, freeze, target, showMark}) {
  const {invalidate} = useThree();
  const assembly = useMemo(() => {
    const copy = template.clone();
    const parts = {};
    copy.traverse((o) => {
      if (o.name) parts[o.name] = o;
    });
    return {copy, parts};
  }, [template]);
  const {copy, parts} = assembly;
  const tween = useRef({});
  const mark = useRef(null);
  const rig = useRef(null);
  // Map the calibrated cylindrical body to the straight part of the kit's bottle.
  const scale = 1.85 / (bottle.body_height_cm * UNIT_CM);
  const sample = flowSample(station, bottle);
  const id = station?.bottle_id;
  const measured = station?.measured_net_g;
  useLayoutEffect(() => {
    const state = tween.current;
    const snap = freeze || state.id !== id || matchMedia('(prefers-reduced-motion: reduce)').matches;
    const level = sample.level * scale;
    const position = sample.position * 0.89;
    state.id = id;
    state.from = snap ? level : (state.height ?? level);
    state.startX = snap ? position : (state.x ?? position);
    state.at = performance.now();
    state.snap = snap;
    invalidate();
  }, [id, sample.level, sample.position, sample.flow, scale, freeze, invalidate]);
  useFrame(({camera}) => {
    // Keep each machine above its own readings even when the camera rotates.
    const horizontal = Math.atan2(camera.position.x, camera.position.z);
    rig.current.position.set(offset * Math.cos(horizontal), 0, -offset * Math.sin(horizontal));
    const t = tween.current;
    const ratio = t.snap ? 1 : Math.min(1, (performance.now() - t.at) / 105);
    t.height = t.from + (sample.level * scale - t.from) * ratio;
    t.x = t.startX + (sample.position * 0.89 - t.startX) * ratio;
    const {water, jet, bottle: container} = parts;
    container.position.x = t.x;
    if (mark.current) mark.current.position.x = t.x;
    water.visible = t.height > 0.0001;
    water.scale.y = Math.max(0.001, t.height);
    water.position.y = -1.8 + t.height / 2;
    jet.visible = sample.flow > 0.05 && ['FILLING', 'RESIDUAL_FLOW', 'SETTLING'].includes(station?.stage);
    jet.scale.y = 3.02 - t.height;
    jet.scale.x = jet.scale.z = Math.min(1, Math.sqrt(Math.max(0, sample.flow) / 10));
    jet.position.y = 1.22 - jet.scale.y / 2;
    for (let i = -1; i < 2; i++) parts['pump' + i].visible = !!station?.pump_on;
    for (let i = 0; i < 12; i++) parts['led' + i].visible = i < Math.round(((measured || 0) / target) * 12);
    if (ratio < 1) invalidate();
  });
  return (
    <group ref={rig}>
      <primitive object={copy} />
      {showMark && (
        <mesh ref={mark} position={[0, -1.8 + liquidHeight(target, bottle) * scale, 1.06]}>
          <boxGeometry args={[0.66, 0.026, 0.02]} />
          <meshBasicMaterial color="#f1b269" />
        </mesh>
      )}
    </group>
  );
}

function Scene({stations, reset, bottle, freeze, target}) {
  const {gl, scene, size, invalidate} = useThree();
  const spacing = Math.max(2.72, (1.85 * size.width) / size.height);
  const template = useMemo(buildStation, []);
  useEffect(() => {
    const env = new PMREMGenerator(gl),
      room = new RoomEnvironment();
    const resource = env.fromScene(room, 0.04);
    scene.environment = resource.texture;
    env.dispose();
    room.dispose();
    invalidate();
    return () => {
      scene.environment = null;
      resource.dispose();
      disposeStation(template);
    };
  }, [gl, scene, template, invalidate]);
  return (
    <>
      <Camera reset={reset} />
      <directionalLight
        position={[2, 7, 4]}
        intensity={0.45}
        castShadow
        shadow-mapSize-width={512}
        shadow-mapSize-height={512}
        shadow-camera-left={-11}
        shadow-camera-right={11}
        shadow-camera-top={6}
        shadow-camera-bottom={-6}
        shadow-normalBias={0.03}
      />
      <mesh position={[0, -3.1, 0]} rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[24, 24]} />
        <shadowMaterial transparent opacity={0.23} />
      </mesh>
      {(reset.pair ? SIDES : [reset.camera]).map((key, index) => (
        <FillingStation3D
          key={key}
          template={template}
          target={target}
          bottle={bottle}
          freeze={freeze}
          station={stations?.[key]}
          showMark={reset.camera !== 'single'}
          offset={reset.pair ? (index ? spacing : -spacing) : 0}
        />
      ))}
    </>
  );
}

export default function StationScene({
  stations,
  config,
  bottle,
  freeze,
  single = false,
  cameraReset = 0,
  presenting = false,
}) {
  const [view, change] = useState({camera: single ? 'single' : 'overview'});
  const [hidden, hide] = useState(false);
  const [lost, lose] = useState(false);
  const reset = useMemo(
    () => ({
      camera: presenting ? 'overview' : view.camera,
      pair: presenting || view.camera === 'overview',
      cameraReset,
    }),
    [view, cameraReset, presenting],
  );
  const available = !!window.WebGL2RenderingContext && !lost;
  return (
    <>
      {!single && (
        <div className="comparison-scene-controls">
          <div className="comparison-camera" aria-label="Camera view">
            {Object.entries({overview: 'Both stations', conventional: 'Conventional', ml: 'Machine learning'}).map(
              ([camera, name]) => (
                <button
                  key={camera}
                  disabled={!available || hidden}
                  aria-pressed={view.camera === camera}
                  onClick={() => change({camera})}
                >
                  {name}
                </button>
              ),
            )}
          </div>
          {available && (
            <button aria-pressed={hidden} onClick={() => hide(!hidden)}>
              {hidden ? 'Show 3D' : 'Hide 3D'}
            </button>
          )}
        </div>
      )}
      {!available ? (
        unavailable
      ) : hidden && !presenting ? null : (
        <div
          className="comparison-canvas"
          role="img"
          aria-label={single ? 'Simulated filling station' : 'Simulated filling stations · ' + reset.camera}
          onDoubleClick={() => change({...view})}
        >
          <WebGLBoundary>
            <Canvas
              orthographic
              shadows="percentage"
              dpr={[1, 1.35]}
              frameloop="demand"
              gl={{antialias: true, powerPreference: 'low-power'}}
              camera={{position: [3.2, 3.6, 14], near: 0.1, far: 55}}
              fallback={unavailable}
              onCreated={({gl}) =>
                gl.domElement.addEventListener(
                  'webglcontextlost',
                  () => {
                    // R3F disposes the old context after Hide 3D or a route change.
                    if (gl.domElement.isConnected) lose(true);
                  },
                  {once: true},
                )
              }
            >
              <Scene
                stations={stations}
                reset={reset}
                bottle={bottle}
                freeze={freeze}
                target={config?.target_g || 80}
              />
            </Canvas>
          </WebGLBoundary>
        </div>
      )}
    </>
  );
}
