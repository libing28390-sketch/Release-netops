import React, { useEffect, useMemo, useRef } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import { DeviceHealthStatus } from '../../types';

type StatusChannel = 'power' | 'system' | 'alarm';

interface FaceplateStatusLedsProps { width: number; height: number; healthStatus: DeviceHealthStatus;}

const CHANNELS: readonly StatusChannel[] = ['power', 'system', 'alarm'];
const _ledDummy = new THREE.Object3D();
const _ledColor = new THREE.Color();

function resolveLedColorHex(channel: StatusChannel, healthStatus: DeviceHealthStatus, time: number): string {
  if (healthStatus === 'offline') return '#1f2937';
  if (channel === 'power') return '#42f5a7';
  if (channel === 'system') {
    if (healthStatus === 'critical') return Math.sin(time * 8) > -0.2 ? '#ff5b61' : '#7f1d1d';
    if (healthStatus === 'warning' || healthStatus === 'healthy') return '#42f5a7';
    return '#8aa4b8';
  }
  if (healthStatus === 'critical') return Math.sin(time * 11) > 0 ? '#ff4f58' : '#3b1014';
  if (healthStatus === 'warning') return Math.sin(time * 5.5) > 0 ? '#ffc34d' : '#422c08';
  return healthStatus === 'unknown' ? '#263542' : '#1b2a31';
}

/**
 * Instanced three-lamp status cluster for procedural faceplates.
 * Uses a single InstancedMesh (1 draw call vs 6) with throttled zero-allocation updates.
 */
export const FaceplateStatusLeds: React.FC<FaceplateStatusLedsProps> = React.memo(({width, height, healthStatus,}) => {
  const meshRef = useRef<THREE.InstancedMesh>(null);
  const lastTickRef = useRef(-1);
  const clusterX = -(width / 2) + Math.min(0.28, Math.max(0.2, width * 0.1));
  const clusterY = height / 2 - Math.min(0.09, Math.max(0.065, height * 0.18));
  const geometry = useMemo(() => new THREE.CylinderGeometry(0.027, 0.027, 0.012, 12), []);
  const material = useMemo( () => new THREE.MeshBasicMaterial({ color: '#ffffff', toneMapped: false }), [], );
  useEffect(() => () => { geometry.dispose(); material.dispose(); }, [geometry, material]);
  useEffect(() => {
    lastTickRef.current = -1;
    const inst = meshRef.current;
    if (!inst) return;
    for (let i = 0; i < CHANNELS.length; i++) {
      _ledDummy.position.set((i - 1) * 0.095, 0, 0);
      _ledDummy.rotation.set(Math.PI / 2, 0, 0);
      _ledDummy.scale.set(1, 1, 1);
      _ledDummy.updateMatrix();
      inst.setMatrixAt(i, _ledDummy.matrix);
      inst.setColorAt(i, _ledColor.set(resolveLedColorHex(CHANNELS[i], healthStatus, 0)));
    }
    inst.instanceMatrix.needsUpdate = true;
    if (inst.instanceColor) inst.instanceColor.needsUpdate = true;
  }, [healthStatus]);
  useFrame(({ clock }) => {
    const inst = meshRef.current;
    if (!inst || (healthStatus !== 'critical' && healthStatus !== 'warning')) return;
    const t = clock.elapsedTime;
    if (t - lastTickRef.current < 0.08) return;
    lastTickRef.current = t;
    for (let i = 0; i < CHANNELS.length; i++) {
      inst.setColorAt(i, _ledColor.set(resolveLedColorHex(CHANNELS[i], healthStatus, t)));
    }
    if (inst.instanceColor) inst.instanceColor.needsUpdate = true;
  });
  return (
    <group position={[clusterX, clusterY, 0.015]}>
      <mesh position={[0.08, 0, -0.012]}> <boxGeometry args={[0.34, 0.13, 0.024]} /> <meshStandardMaterial color="#101923" roughness={0.55} metalness={0.55} /> </mesh>
      <instancedMesh ref={meshRef} args={[geometry, material, CHANNELS.length]} />
    </group>
  );
});

export default FaceplateStatusLeds;

