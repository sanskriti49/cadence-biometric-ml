import { forwardRef } from "react";


const Button = forwardRef(function Button(
	{ variant = "secondary", className = "", type = "button", ...props },
	ref,
) {
	return (
		<button
			ref={ref}
			type={type}
			className={`cx-button cx-button--${variant} ${className}`.trim()}
			{...props}
		/>

	);
});
export default Button;
