output "dispatcher_url" {
  value       = "http://${digitalocean_droplet.bot[0].ipv4_address}:8000"
  description = "Point the harness here: uv run run_test.py --dispatcher <this>"
}

output "droplet_ips" {
  value = [for d in digitalocean_droplet.bot : d.ipv4_address]
}

output "slot_count" {
  value = var.droplet_count * var.slots_per_droplet
}

output "hourly_cost_note" {
  value = "${var.droplet_count}x ${var.droplet_size} — check current price at https://www.digitalocean.com/pricing/droplets; tear down with `terraform destroy` when done"
}
