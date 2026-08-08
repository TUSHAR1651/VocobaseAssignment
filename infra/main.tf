# Image registry: everything lives (and dies) with this project.
resource "google_artifact_registry_repository" "vocobase" {
  location      = var.gcp_region
  repository_id = "vocobase"
  format        = "DOCKER"
}

# Bot host VMs. GCP runs metadata startup-script as root on first boot;
# the script installs docker and launches the warm bot containers.
resource "google_compute_instance" "bot" {
  count        = var.vm_count
  name         = "vocobase-bot-${count.index + 1}"
  machine_type = var.machine_type
  zone         = var.gcp_zone
  tags         = ["vocobase"]

  # Resizing (machine_type change) stops and restarts the instance in place.
  allow_stopping_for_update = true

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 30
    }
  }

  network_interface {
    network = "default"
    access_config {} # ephemeral public IP
  }

  # Default compute service account with cloud-platform scope: lets the VM
  # pull from this project's Artifact Registry via a metadata access token.
  service_account {
    scopes = ["cloud-platform"]
  }

  depends_on = [google_artifact_registry_repository.vocobase]

  metadata = {
    ssh-keys = "${var.ssh_user}:${file(pathexpand(var.ssh_public_key_path))}"
    startup-script = templatefile("${path.module}/templates/cloud-init-bot.sh.tftpl", {
      registry_host    = "${var.gcp_region}-docker.pkg.dev"
      ghcr_user        = var.ghcr_user
      ghcr_token       = var.ghcr_token
      bot_image        = var.bot_image
      slots_per_vm     = var.slots_per_vm
      deepgram_api_key = var.deepgram_api_key
      cartesia_api_key = var.cartesia_api_key
      groq_api_key     = var.groq_api_key
      llm_model        = var.llm_model
      openai_api_key   = var.openai_api_key
    })
  }
}

locals {
  # The dispatcher's world: every slot on every VM.
  # Control goes over the VPC's internal IPs; callers' WebRTC offers go to
  # the public IPs.
  slots = flatten([
    for vi, vm in google_compute_instance.bot : [
      for s in range(1, var.slots_per_vm + 1) : {
        id          = "vm${vi + 1}-s${s}"
        control_url = "http://${vm.network_interface[0].network_ip}:${8200 + s}"
        offer_url   = "http://${vm.network_interface[0].access_config[0].nat_ip}:${8100 + s}/api/offer"
      }
    ]
  ])
  vm1_public_ip = google_compute_instance.bot[0].network_interface[0].access_config[0].nat_ip
}

# Dispatcher lives on VM 1. It needs the full slot map, which only exists
# after every VM has an IP — hence a provisioner step rather than the
# startup script.
resource "terraform_data" "dispatcher" {
  triggers_replace = [jsonencode(local.slots), var.dispatcher_image]

  connection {
    type        = "ssh"
    host        = local.vm1_public_ip
    user        = var.ssh_user
    private_key = file(pathexpand(var.ssh_private_key_path))
  }

  provisioner "remote-exec" {
    inline = [
      "timeout 600 bash -c 'until [ -f /opt/vocobase-initialized ]; do sleep 5; done'",
      "sudo mkdir -p /etc/dispatcher",
    ]
  }

  provisioner "file" {
    content     = jsonencode(local.slots)
    destination = "/tmp/slots.json"
  }

  provisioner "remote-exec" {
    inline = [
      "sudo mv /tmp/slots.json /etc/dispatcher/slots.json",
      "sudo docker rm -f dispatcher || true",
      "sudo docker pull ${var.dispatcher_image}",
      join(" ", [
        "sudo docker run -d --name dispatcher --restart always",
        "-p 8000:8000",
        "-v /etc/dispatcher:/etc/dispatcher:ro",
        "-e SLOTS_FILE=/etc/dispatcher/slots.json",
        var.dispatcher_image,
      ]),
    ]
  }
}

# In-region harness VM: real deployments serve callers from nearby ingress,
# so the official measurement runs from the same region. (An intercontinental
# caller adds pure network RTT that says nothing about the system.)
resource "google_compute_instance" "harness" {
  name         = "vocobase-harness"
  machine_type = "e2-standard-4"
  zone         = var.gcp_zone
  tags         = ["vocobase"]

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 20
    }
  }

  network_interface {
    network = "default"
    access_config {}
  }

  metadata = {
    ssh-keys = "${var.ssh_user}:${file(pathexpand(var.ssh_public_key_path))}"
  }
}

# ---- firewall (default network) ----------------------------------------

# Public: SSH, dispatcher API, WebRTC signaling + media.
resource "google_compute_firewall" "vocobase_external" {
  name    = "vocobase-external"
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["22", "8000", "8101-8110"]
  }
  allow {
    protocol = "udp"
    ports    = ["1024-65535"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["vocobase"]
}

# Slot control endpoints: VM-to-VM only.
resource "google_compute_firewall" "vocobase_control" {
  name    = "vocobase-control-internal"
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["8201-8210"]
  }

  source_tags = ["vocobase"]
  target_tags = ["vocobase"]
}
