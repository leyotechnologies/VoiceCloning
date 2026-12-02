import shutil
import psutil
import torch

print('=== SYSTEM RESOURCES ===')
print(f'System RAM: {psutil.virtual_memory().total / (1024**3):.2f} GB')
print(f'System RAM Available: {psutil.virtual_memory().available / (1024**3):.2f} GB')
print(f'System RAM Used: {psutil.virtual_memory().used / (1024**3):.2f} GB')
print(f'System RAM Percentage: {psutil.virtual_memory().percent}%')

print()
print('=== GPU INFO ===')
print(f'GPU Available: {torch.cuda.is_available()}')
if torch.cuda.is_available():
    print(f'GPU Name: {torch.cuda.get_device_name(0)}')
    print(f'CUDA Version: {torch.version.cuda}')
    print(f'GPU Memory Total: {torch.cuda.get_device_properties(0).total_memory / (1024**3):.2f} GB')
    print(f'GPU Memory Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB')
    print(f'GPU Memory Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB')