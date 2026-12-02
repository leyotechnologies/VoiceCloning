import omnivoice
import inspect

print("--- OmniVoice methods ---")
print([m[0] for m in inspect.getmembers(omnivoice.OmniVoice, predicate=inspect.isfunction)])
print("\n--- from_pretrained signature ---")
print(inspect.signature(omnivoice.OmniVoice.from_pretrained))
print("\n--- generate signature ---")
print(inspect.signature(omnivoice.OmniVoice.generate))
print("\n--- create_voice_clone_prompt signature ---")
print(inspect.signature(omnivoice.OmniVoice.create_voice_clone_prompt))
