variable "gcp_project" {
  description = "GCP project id (top bar of console.cloud.google.com)"
  type        = string
}

variable "gcp_region" {
  description = "us-central1 keeps RTT to Deepgram/Groq/Cartesia (US-hosted) low"
  type        = string
  default     = "us-central1"
}

variable "gcp_zone" {
  type    = string
  default = "us-central1-a"
}

variable "machine_type" {
  description = "e2-standard-2 = 2 vCPU / 8 GB ≈ $0.067/hr — free under the trial credit"
  type        = string
  default     = "e2-standard-2"
}

variable "vm_count" {
  description = "Number of bot host VMs (the slow ~90s scaling path — always behind the pool)"
  type        = number
  default     = 2
}

variable "slots_per_vm" {
  description = "Warm bot containers per VM"
  type        = number
  default     = 10
}

variable "ssh_user" {
  type    = string
  default = "ubuntu"
}

variable "ssh_public_key_path" {
  type    = string
  default = "~/.ssh/id_ed25519.pub"
}

variable "ssh_private_key_path" {
  type    = string
  default = "~/.ssh/id_ed25519"
}

variable "bot_image" {
  description = "Bot container image (public GHCR path recommended)"
  type        = string
}

variable "dispatcher_image" {
  description = "Dispatcher container image"
  type        = string
}

variable "ghcr_user" {
  description = "GHCR username — only needed if images are private"
  type        = string
  default     = ""
}

variable "ghcr_token" {
  description = "GHCR read-only token — only needed if images are private"
  type        = string
  default     = ""
  sensitive   = true
}

variable "deepgram_api_key" {
  type      = string
  sensitive = true
}

variable "cartesia_api_key" {
  type      = string
  sensitive = true
}

variable "groq_api_key" {
  description = "Groq free-tier key; when set the bot uses Groq as its LLM"
  type        = string
  default     = ""
  sensitive   = true
}

variable "llm_model" {
  description = "LLM model id (Groq model when groq_api_key is set)"
  type        = string
  default     = "llama-3.1-8b-instant"
}

variable "openai_api_key" {
  description = "Only used when groq_api_key is empty"
  type        = string
  default     = ""
  sensitive   = true
}
