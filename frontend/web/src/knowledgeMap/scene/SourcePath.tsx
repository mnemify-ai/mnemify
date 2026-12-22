// Only show a connection when retrieval reported one. Older recordings and
// directly matched sources get a single destination marker.
import { Line } from '@react-three/drei';
import { useFrame, useThree } from '@react-three/fiber';
import { useMemo, useRef } from 'react';
import { Mesh, QuadraticBezierCurve3, Vector3 } from 'three';
import { useKnowledgeMapStore, type HighlightLocation } from '../store';
import type { RenderData } from '../types';
import { buildRegionTerrain } from '../util/regionTerrain';
import { HIGHLIGHT_ACCENT, ORB_LIFT } from './HighlightBeacons';

export function SourcePath(props: { data: RenderData; yScale: number }) {
  const highlight = useKnowledgeMapStore((s) => s.askHighlight);
  return highlight?.path ? (
    <SelectedPath key={highlight.token} {...props} {...highlight.path} />
  ) : null;
}

function SelectedPath({ data, yScale, from, to }: {
  data: RenderData;
  yScale: number;
  from?: HighlightLocation;
  to: HighlightLocation;
}) {
  const summits = useKnowledgeMapStore((s) => s.tagSummitPos);
  const terrain = useMemo(() => buildRegionTerrain(data), [data]);
  const points = useMemo(() => {
    function locate(location: HighlightLocation) {
      for (const id of location.tagIds) {
        const p = summits.get(id);
        if (p) return new Vector3(p.x, p.y * yScale + ORB_LIFT, p.z);
      }
      for (const idx of location.regionIdxs) {
        const region = terrain.resolveTerrainRegionIdx(idx);
        const p = region === null ? null : terrain.peakOf(region);
        if (p) return new Vector3(p.x, p.y * yScale + ORB_LIFT, p.z);
      }
    }
    const start = from && locate(from);
    const end = locate(to);
    if (!end || !start || start.distanceTo(end) < 0.1) return end ? [end] : [];
    const mid = start.clone().lerp(end, 0.5);
    mid.y = Math.max(start.y, end.y) + Math.max(6, start.distanceTo(end) * 0.36);
    return new QuadraticBezierCurve3(start, mid, end).getPoints(64);
  }, [summits, terrain, from, to, yScale]);

  const marker = useRef<Mesh>(null);
  const elapsed = useRef(0);
  const invalidate = useThree((s) => s.invalidate);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  useFrame((_, delta) => {
    if (!marker.current || reduced || elapsed.current >= 1) return;
    elapsed.current = Math.min(1, elapsed.current + Math.min(delta, 0.05));
    const t = elapsed.current;
    marker.current.position.copy(points[Math.round(t * (points.length - 1))]);
    marker.current.scale.setScalar(1 + Math.sin(t * Math.PI) * 0.55);
    if (t < 1) invalidate();
  });

  if (!points.length) return null;
  return (
    <group>
      {points.length > 1 && <Line points={points} color={HIGHLIGHT_ACCENT} lineWidth={2} />}
      <mesh ref={marker} position={points[reduced ? points.length - 1 : 0]}>
        <sphereGeometry args={[0.72, 16, 12]} />
        <meshBasicMaterial color="#fff4cc" toneMapped={false} />
      </mesh>
    </group>
  );
}
