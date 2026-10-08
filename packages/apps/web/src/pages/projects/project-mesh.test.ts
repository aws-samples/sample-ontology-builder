import { describe, expect, it } from 'vitest';
import { MESH_HEIGHT, MESH_WIDTH, projectMesh } from './project-mesh';

describe('projectMesh', () => {
  it('is the same mesh every time for the same project, and another for another', () => {
    expect(projectMesh('p-a1')).toEqual(projectMesh('p-a1'));
    expect(projectMesh('p-a1')).not.toEqual(projectMesh('p-b2'));
  });

  it('stays inside its cover, and every node is joined up', () => {
    for (const id of ['p-a1', 'p-b2', 'x', '']) {
      const { nodes, links } = projectMesh(id);
      for (const n of nodes) {
        expect(n.x).toBeGreaterThan(0);
        expect(n.x).toBeLessThan(MESH_WIDTH);
        expect(n.y).toBeGreaterThan(0);
        expect(n.y).toBeLessThan(MESH_HEIGHT);
      }
      const at = (x: number, y: number) => nodes.findIndex((n) => n.x === x && n.y === y);
      const reached = new Set([0]);
      for (let grew = true; grew;) {
        grew = false;
        for (const l of links) {
          const [a, b] = [at(l.x1, l.y1), at(l.x2, l.y2)];
          if (reached.has(a) !== reached.has(b)) {
            reached.add(a).add(b);
            grew = true;
          }
        }
      }
      expect(reached.size).toBe(nodes.length);
    }
  });

  it('draws from its hub outward', () => {
    const { nodes, links } = projectMesh('p-a1');
    const hub = nodes.find((n) => n.order === 0)!;
    expect(hub.lane).toBeNull();
    expect(nodes.filter((n) => n.lane === null)).toHaveLength(1);
    expect([links[0].x1, links[0].x2]).toContain(hub.x);
  });
});
