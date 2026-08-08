resource "digitalocean_ssh_key" "main" {
  name       = "vocobase-assignment"
  public_key = file(pathexpand(var.ssh_public_key_path))
}

resource "digitalocean_droplet" "bot" {
  count    = var.droplet_count
  name     = "vocobase-bot-${count.index + 1}"
  region   = var.region
  size     = var.droplet_size
  image    = "ubuntu-24-04-x64"
  ssh_keys = [digitalocean_ssh_key.main.fingerprint]
  tags     = ["vocobase"]

  user_data = templatefile("${path.module}/templates/cloud-init-bot.sh.tftpl", {
    ghcr_user         = var.ghcr_user
    ghcr_token        = var.ghcr_token
    bot_image         = var.bot_image
    slots_per_droplet = var.slots_per_droplet
    deepgram_api_key  = var.deepgram_api_key
    cartesia_api_key  = var.cartesia_api_key
    groq_api_key      = var.groq_api_key
    llm_model         = var.llm_model
    openai_api_key    = var.openai_api_key
  })
}

locals {
  # The dispatcher's world: every slot on every droplet.
  # Control goes over the VPC (private IPs); callers' WebRTC offers go to
  # the public IPs.
  slots = flatten([
    for di, d in digitalocean_droplet.bot : [
      for s in range(1, var.slots_per_droplet + 1) : {
        id          = "vm${di + 1}-s${s}"
        control_url = "http://${d.ipv4_address_private}:${8200 + s}"
        offer_url   = "http://${d.ipv4_address}:${8100 + s}/api/offer"
      }
    ]
  ])
}

# Dispatcher lives on droplet 1. It needs the full slot map, which only
# exists after every droplet has an IP — hence a provisioner step rather
# than cloud-init.
resource "terraform_data" "dispatcher" {
  triggers_replace = [jsonencode(local.slots), var.dispatcher_image]

  connection {
    type        = "ssh"
    host        = digitalocean_droplet.bot[0].ipv4_address
    user        = "root"
    private_key = file(pathexpand(var.ssh_private_key_path))
  }

  provisioner "remote-exec" {
    inline = ["cloud-init status --wait || true", "mkdir -p /etc/dispatcher"]
  }

  provisioner "file" {
    content     = jsonencode(local.slots)
    destination = "/etc/dispatcher/slots.json"
  }

  provisioner "remote-exec" {
    inline = [
      "docker rm -f dispatcher || true",
      "docker pull ${var.dispatcher_image}",
      join(" ", [
        "docker run -d --name dispatcher --restart always",
        "-p 8000:8000",
        "-v /etc/dispatcher:/etc/dispatcher:ro",
        "-e SLOTS_FILE=/etc/dispatcher/slots.json",
        var.dispatcher_image,
      ]),
    ]
  }
}

resource "digitalocean_firewall" "vocobase" {
  name = "vocobase-assignment"
  tags = ["vocobase"]

  inbound_rule {
    protocol         = "tcp"
    port_range       = "22"
    source_addresses = [var.ssh_source_cidr]
  }

  # dispatcher API (harness entry point)
  inbound_rule {
    protocol         = "tcp"
    port_range       = "8000"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }

  # WebRTC signaling (/api/offer on each slot)
  inbound_rule {
    protocol         = "tcp"
    port_range       = "8101-8110"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }

  # slot control endpoints: droplet-to-droplet only
  inbound_rule {
    protocol    = "tcp"
    port_range  = "8201-8210"
    source_tags = ["vocobase"]
  }

  # WebRTC media (ICE/SRTP over ephemeral UDP)
  inbound_rule {
    protocol         = "udp"
    port_range       = "1024-65535"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }

  outbound_rule {
    protocol              = "tcp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "udp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
}
