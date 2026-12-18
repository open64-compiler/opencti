# One-GPU SSH workstation tests

Use a workstation profile to run an OpenCTI application under your Linux account.
Select a physical board by UUID. Each profile specifies its SSH host, absolute
staging directory and nvcc path, GPU model and CUDA target. For example:

```json
{
  "scheduler": "flock",
  "host": "gpu-workstation",
  "staging": "/home/shin/opencti-ada",
  "nvcc": "/home/shin/.local/opt/cuda-13.0.48/bin/nvcc",
  "gpu": {
    "uuid": "GPU-0381ad70-db68-5358-de73-9721a6e11456",
    "model": "NVIDIA RTX 5000 Ada Generation",
    "target": "cuda/sm_89"
  }
}
```

From this OpenCTI checkout, start a job with a fresh results directory:

```sh
python3 -m cti.workstation_gpu submit --profile board.json --unit /path/to/CUDA/ada \
    --results /path/to/new-run --artifact gemm-output.f32 --artifact kernel.sass
```

The unit has a tmconfig and a Src directory containing the executable
run-cti-test.sh entry. Its inputs are captured before submission. The worker
checks the UUID, model and compute capability, sets CUDA_VISIBLE_DEVICES to
the single UUID and invokes the entry with the configured NVCC. The application
must exit successfully and produce an empty compare.results. A missing
requested artifact also fails collection.

The worker holds a per-user, per-UUID Linux flock through compilation,
execution and comparison. Different UUIDs can run concurrently. Other user
accounts and processes launched outside this runner have independent access.
Queue plus execution time is limited to 900 seconds. An SSH disconnect leaves
the remote attempt running. Resume the same attempt and collect its verified
artifacts using:

```sh
python3 -m cti.workstation_gpu resume --results /path/to/new-run
```

To queue applications together with CPU regressions, register their requirements with the [managed dTM pool](dtm-native-provider.md#configure-mixed-cpu-and-gpu-scheduling). Both interfaces use the same workstation UUID lock. The H20 Slurm workflow continues to use cti.remote_gpu.
