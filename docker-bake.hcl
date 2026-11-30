group "release" {
  targets = ["backend", "frontend"]
}

target "backend" {
  context    = "."
  dockerfile = "Dockerfile"
  target     = "backend"
  platforms  = ["linux/amd64"]
}

target "frontend" {
  context    = "."
  dockerfile = "Dockerfile"
  target     = "frontend"
  platforms  = ["linux/amd64"]
}
