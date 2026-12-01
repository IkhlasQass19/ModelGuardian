output "cluster_id" {
  description = "Use with oci ce cluster create-kubeconfig from a network that can reach the private endpoint."
  value       = oci_containerengine_cluster.guardian.id
}

output "node_pool_id" {
  value = oci_containerengine_node_pool.guardian.id
}
