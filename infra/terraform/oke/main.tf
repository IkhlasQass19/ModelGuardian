resource "oci_containerengine_cluster" "guardian" {
  compartment_id     = var.compartment_id
  name               = "modelguardian"
  kubernetes_version = var.kubernetes_version
  vcn_id             = var.vcn_id
  type               = "BASIC_CLUSTER"

  cluster_pod_network_options {
    cni_type = "FLANNEL_OVERLAY"
  }

  endpoint_config {
    subnet_id            = var.api_subnet_id
    is_public_ip_enabled = false
  }

  options {
    kubernetes_network_config {
      pods_cidr     = var.pods_cidr
      services_cidr = var.services_cidr
    }
  }
}

resource "oci_containerengine_node_pool" "guardian" {
  cluster_id         = oci_containerengine_cluster.guardian.id
  compartment_id     = var.compartment_id
  kubernetes_version = var.kubernetes_version
  name               = "modelguardian-x86"
  node_shape         = "VM.Standard.E4.Flex"

  node_shape_config {
    ocpus         = 1
    memory_in_gbs = 8
  }

  node_source_details {
    source_type = "IMAGE"
    image_id    = var.worker_image_id
  }

  node_config_details {
    size = var.worker_count

    dynamic "placement_configs" {
      for_each = var.availability_domains
      content {
        availability_domain = placement_configs.value
        subnet_id           = var.worker_subnet_id
      }
    }

    node_pool_pod_network_option_details {
      cni_type = "FLANNEL_OVERLAY"
    }
  }
}
