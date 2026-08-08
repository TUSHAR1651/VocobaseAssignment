variable "do_token" {
  description = "DigitalOcean personal access token"
  type        = string
  sensitive   = true
}

variable "region" {
  description = "DO region. nyc3 keeps RTT to Deepgram/OpenAI/Cartesia (US-hosted) low; the trade-off is a longer WebRTC handshake from a non-US harness."
  type        = string
  default     = "nyc3"
}

variable "droplet_size" {
  description = "Droplet size for bot hosts. s-4vcpu-8gb ≈ $0.071/hr; use s-2vcpu-4gb if measured memory allows."
  type        = string
  default     = "s-4vcpu-8gb"
}

variable "droplet_count" {
  description = "Number of bot host VMs (the slow ~90s scaling path — always behind the pool)"
  type        = number
  default     = 2
}

variable "slots_per_droplet" {
  description = "Warm bot containers per VM"
  type        = number
  default     = 10
}

variable "ssh_public_key_path" {
  type    = string
  default = "~/.ssh/id_ed25519.pub"
}

variable "ssh_private_key_path" {
  type    = string
  default = "~/.ssh/id_ed25519"
}

variable "ssh_source_cidr" {
  description = "CIDR allowed to SSH (tighten to your-ip/32)"
  type        = string
  default     = "0.0.0.0/0"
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

variable "cartesia_api_key" {
  type      = string
  sensitive = true
}
