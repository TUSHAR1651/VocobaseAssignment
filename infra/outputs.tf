output "dispatcher_url" {
  value       = "http://${local.vm1_public_ip}:8000"
  description = "Point the harness here: uv run run_test.py --dispatcher <this>"
}

output "vm_ips" {
  value = [for vm in google_compute_instance.bot : vm.network_interface[0].access_config[0].nat_ip]
}

output "harness_ip" {
  value = google_compute_instance.harness.network_interface[0].access_config[0].nat_ip
}

output "slot_count" {
  value = var.vm_count * var.slots_per_vm
}

output "hourly_cost_note" {
  value = "${var.vm_count}x ${var.machine_type} ≈ $0.067/hr each (covered by trial credit); tear down with `terraform destroy` when done"
}
