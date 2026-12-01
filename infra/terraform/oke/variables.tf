variable "region" {
  description = "OCI region containing the network and worker image."
  type        = string
}

variable "compartment_id" {
  description = "OCID of the workload compartment."
  type        = string
}

variable "vcn_id" {
  description = "Existing VCN with private routing to OCI services and container registries."
  type        = string
}

variable "api_subnet_id" {
  description = "Regional private subnet for the OKE API endpoint."
  type        = string
}

variable "worker_subnet_id" {
  description = "Regional private subnet for the managed x86 worker nodes."
  type        = string
}

variable "availability_domains" {
  description = "Tenancy-specific AD names for the regional worker subnet."
  type        = set(string)

  validation {
    condition     = length(var.availability_domains) > 0
    error_message = "Supply at least one availability domain."
  }
}

variable "kubernetes_version" {
  description = "Exact OKE-supported Kubernetes version, including the leading v."
  type        = string
}

variable "worker_image_id" {
  description = "Region-specific OKE managed x86 image OCID compatible with the selected Kubernetes version."
  type        = string
}

variable "worker_count" {
  type        = number
  description = "Number of billable worker VMs, split over available placements."
  default     = 2

  validation {
    condition     = var.worker_count >= 1 && floor(var.worker_count) == var.worker_count
    error_message = "worker_count must be a positive integer."
  }
}

variable "pods_cidr" {
  description = "Flannel pod address range outside the VCN, routed peers and services range."
  type        = string
  default     = "10.244.0.0/16"
}

variable "services_cidr" {
  description = "Cluster service address range outside the pod, VCN and routed peer ranges."
  type        = string
  default     = "10.96.0.0/16"
}
