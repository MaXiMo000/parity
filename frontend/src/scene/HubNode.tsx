import { Text } from '@react-three/drei'
import type { LaidOutVirtualNode } from './layout'

/** A synthetic GraphQL landmark (Query/Mutation roots, and the types fields
 * return). Not a sendable operation, so not clickable and always in the
 * neutral palette. A root hub is a larger icosahedron; a type hub is a
 * smaller octahedron. */
export function HubNode({ node }: { node: LaidOutVirtualNode }) {
  const isRoot = node.kind === 'graphql_root'

  return (
    <group position={[node.x, node.y, node.z]}>
      <mesh>
        {isRoot ? <icosahedronGeometry args={[0.5, 0]} /> : <octahedronGeometry args={[0.38, 0]} />}
        <meshStandardMaterial
          color="#7C879C"
          emissive="#7C879C"
          emissiveIntensity={isRoot ? 0.25 : 0.12}
          roughness={0.6}
          metalness={0.1}
          wireframe
        />
      </mesh>
      <Text
        position={[0, isRoot ? 0.75 : 0.58, 0]}
        fontSize={isRoot ? 0.24 : 0.18}
        color="#7C879C"
        anchorX="center"
        anchorY="bottom"
      >
        {node.label}
      </Text>
    </group>
  )
}
